"""The add-on skeleton: triage Zammad tickets and collect operator feedback.

Three passes, all idempotent:

  triage    — every ticket without the `tp:triaged` tag gets classified, routed,
              tagged and an internal note with the draft (FR-1..FR-6).
              Records are appended to data/live/drafts.jsonl.
  feedback  — every triaged ticket that already has an outgoing agent reply is
              compared against the draft -> accepted / edited / rejected (FR-7).
              Records are appended to data/live/operator_actions.jsonl.
  shadow    — SHADOW MODE: every triaged ticket is re-triaged by a second engine,
              purely for comparison. Records are appended to data/live/shadow.jsonl.

Shadow mode is deliberately a third pass, not a second engine call bolted onto
pass_triage. A shadow engine exists to answer "would the other engine have served
operators better?" — a question that can only be answered honestly if the shadow run
can never influence what the operator actually sees. Bolting it into pass_triage would
mean every operator-facing ticket now waits on two model calls instead of one, and any
bug in the shadow engine (a bad prompt, a slow model, an exception) could take down the
live path. Running it as its own pass, after the fact, on its own schedule, means the
shadow engine is physically incapable of touching the helpdesk: see pass_shadow's
contract comment below.

  python scripts/zammad_worker.py --login admin@technova.test --password ... --pass both
  python scripts/zammad_worker.py --login ... --password ... --pass shadow --shadow-engine llm
  python scripts/zammad_worker.py --login ... --password ... --pass all --engine ab

ENGINE ALTERNATION (--engine ab)

The shadow counterfactual above only tells the truth if the operator's sent text was,
at least some of the time, actually the SHADOW engine's draft. With a fixed primary
(--engine rules, say) the operator only ever sees and edits the rules engine's drafts,
so "mean edit_ratio of what was actually shown" trivially favours rules — not because
it drafts better, but because it is the only engine that was ever graded on live edits.
The llm column in that comparison measures phrasing distance from a template nobody
asked it to match, which is not a measurement of draft quality at all.

--engine ab fixes this by alternating which engine is primary per ticket (assign_arm,
below) and pointing --shadow-engine at the complement by default: every ticket still
gets exactly one engine's draft posted to Zammad and one shadow draft recorded, but
across the whole run each engine spends some tickets as the one the operator actually
worked from. See scripts/eval_shadow.py's new A/B section for the report this unlocks.
"""

import argparse
import difflib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import triage as rules_engine                       # noqa: E402
from zammad_seed import Api, load_jsonl             # noqa: E402

# Which engine does the triage. Set once in main(); pass_triage only knows the contract,
# which is the point — swapping the engine changes nothing downstream.
ENGINE = rules_engine.triage
MODEL_VERSION = rules_engine.MODEL_VERSION


def build_engine(name, host=None, model=None):
    """'rules' or 'llm' -> (engine_callable, version_string).

    Pulled out of use_engine() so shadow mode can hold two engines alive at the same
    time (the primary one pass_triage/pass_feedback use, plus a shadow one pass_shadow
    uses) without them fighting over the same module globals. use_engine() below is
    kept as a thin wrapper that still sets ENGINE/MODEL_VERSION, so nothing that only
    needs one engine (the CLI's primary engine, the existing tests) has to change.
    """
    if name == "rules":
        return rules_engine.triage, rules_engine.MODEL_VERSION
    import triage_llm                                # noqa: E402  (optional dependency)
    llm = triage_llm.Llm(host or triage_llm.HOST, model or triage_llm.MODEL)
    ok, names = llm.ping()
    if not ok:
        raise SystemExit(f"Модель {llm.model} недоступна на {llm.host}. "
                         f"Наявні: {', '.join(names) or '—'}")
    # a fresh client per ticket, so latency and tokens are per-ticket, not cumulative
    engine = lambda *a, **kw: triage_llm.triage(          # noqa: E731
        *a, llm=triage_llm.Llm(llm.host, llm.model), **kw)
    return engine, triage_llm.MODEL_VERSION


def use_engine(name, host=None, model=None):
    """'rules' or 'llm'. Sets the ENGINE/MODEL_VERSION globals and returns the version."""
    global ENGINE, MODEL_VERSION
    ENGINE, MODEL_VERSION = build_engine(name, host, model)
    return MODEL_VERSION


def assign_arm(zammad_id, engines):
    """Which engine is primary for this ticket, under --engine ab.

    Deterministic: zammad_id % len(engines). This matters because pass_triage is
    idempotent and gets re-run constantly -- every manual pass, every --watch poll --
    relying on the tp:triaged tag to skip work already done. A random or counter-based
    choice would be free to hand the same ticket a different primary on a later run
    (the counter resets, the RNG isn't seeded the same way twice), which would silently
    corrupt the very A/B this feature exists to make honest: the report would end up
    mixing "primary" drafts from two different engines for one ticket across runs. A
    pure function of the ticket id has none of that risk, and it's trivially
    inspectable -- anyone can recompute by hand which engine a given ticket got.

    engines is an ordered list of engine names (e.g. ["rules", "llm"]); a single-engine
    "pool" always returns that one engine, same as the fixed-engine mode would.
    """
    return engines[zammad_id % len(engines)]


def complement_arm(primary_arm, engines):
    """The shadow engine under --shadow-engine complement: whichever pool engine was
    NOT primary for this ticket.

    With the default two-engine pool (rules, llm) that's unambiguous -- "the other
    one". A pool with more than two engines has no single well-defined complement, so
    this picks the next engine after the primary in pool order, wrapping around:
    deterministic and cheap, even though the report this feature exists for (see
    eval_shadow.py) is really built around a two-engine A/B.
    """
    i = engines.index(primary_arm)
    return engines[(i + 1) % len(engines)]


def resolve_shadow_engine(primary_name, shadow_arg):
    """Picks the shadow engine name: the explicit --shadow-engine if given, else a
    default that depends on the primary.

    Under --engine ab there is no single "opposite" engine -- the primary itself
    alternates per ticket -- so the honest default is "complement": shadow whichever
    pool engine was NOT primary for that specific ticket (see complement_arm()). An
    explicit --shadow-engine rules/llm is still honoured under ab if asked for (a fixed
    shadow compared against an alternating primary is a legitimate, if different,
    comparison); it's just not the default.

    For a fixed primary (rules or llm), the default is the other engine, and
    "complement" is refused: there is only one primary, so "not primary" already means
    a single fixed engine, and asking for "complement" there suggests a mistaken belief
    that the primary alternates. Comparing an engine with itself is also refused --
    that can only ever "agree" 100%, which is not a comparison, so this raises rather
    than silently producing a useless report. Split out from main() so both refusals
    can be unit-tested without a live Zammad or Ollama (see tests/test_shadow.py).
    """
    if primary_name == "ab":
        return shadow_arg or "complement"
    name = shadow_arg or ("llm" if primary_name == "rules" else "rules")
    if name == "complement":
        raise SystemExit("--shadow-engine complement потребує --engine ab.")
    if name == primary_name:
        raise SystemExit(
            "--shadow-engine збігається з --engine "
            f"({name}) — порівнювати двигун сам із собою немає сенсу.")
    return name


TRIAGED_TAG = "tp:triaged"
DRAFT_SUBJECT = "AI draft — review before sending"
META_SEP = "\n\n---\n"
PRIORITY_ID = {"P1": 3, "P2": 2, "P3": 1}
LIVE_DIR = os.path.join(ROOT, "data", "live")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_jsonl(name, row):
    os.makedirs(LIVE_DIR, exist_ok=True)
    with open(os.path.join(LIVE_DIR, name), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


class TicketVanished(Exception):
    """The ticket disappeared between listing it and working on it.

    open_tickets() returns a snapshot; by the time a pass reaches ticket number 40 an
    operator may have deleted, merged or moved number 12. That is ordinary helpdesk
    behaviour, not an error condition -- but an unhandled 404 in the middle of a loop
    takes down the whole pass, including the tickets it had not reached yet. Each pass
    catches this per ticket and moves on.
    """


class Helpdesk:
    """Everything the add-on needs from the ticket system — the port to reimplement
    for another helpdesk."""

    def __init__(self, api):
        self.api = api
        self.groups = {g["name"]: g["id"] for g in api.call("GET", "/api/v1/groups")}

    def open_tickets(self, limit=100):
        return self.api.call("GET", f"/api/v1/tickets?per_page={limit}&page=1") or []

    def tags(self, tid):
        r = self.api.call("GET", f"/api/v1/tags?object=Ticket&o_id={tid}") or {}
        return set(r.get("tags") or [])

    def add_tag(self, tid, tag):
        self.api.call("POST", f"/api/v1/tags/add?object=Ticket&o_id={tid}&item={tag}")

    def articles(self, tid):
        return self.api.call("GET", f"/api/v1/ticket_articles/by_ticket/{tid}") or []

    def customer(self, uid):
        return self.api.call("GET", f"/api/v1/users/{uid}", ok404=True) or {}

    def set_routing(self, tid, group, priority):
        self.api.call("PUT", f"/api/v1/tickets/{tid}",
                      {"group_id": self.groups[group], "priority_id": PRIORITY_ID[priority]})

    def post_note(self, tid, subject, body):
        self.api.call("POST", "/api/v1/ticket_articles",
                      {"ticket_id": tid, "subject": subject, "body": body, "type": "note",
                       "internal": True, "content_type": "text/plain"})

    def send_reply(self, tid, to, subject, body):
        return self.api.call("POST", "/api/v1/ticket_articles",
                             {"ticket_id": tid, "to": to, "subject": subject, "body": body,
                              "type": "email", "internal": False,
                              "content_type": "text/plain"})


def load_reference(data_dir):
    ref = os.path.join(data_dir, "reference")
    customers = {c["email"].lower(): c for c in load_jsonl(os.path.join(ref, "customers.jsonl"))}
    orders = {o["order_id"]: o for o in load_jsonl(os.path.join(ref, "orders.jsonl"))}
    kb = load_jsonl(os.path.join(ref, "kb_articles.jsonl"))
    return customers, orders, kb


BLOCK_END_RE = re.compile(r"(?i)</(div|p|li|tr|h[1-6]|blockquote)>")
BR_RE = re.compile(r"(?i)<br\s*/?>")
TAG_RE = re.compile(r"<[^>]+>")
BLANKS_RE = re.compile(r"\n{3,}")


def to_text(body, content_type=None):
    """Zammad stores what the agent typed in the UI as HTML, while our draft note is
    plain text. Without this the diff counts every <div> as an operator edit and a
    verbatim send shows up as ~16% rewritten."""
    if not body:
        return ""
    s = body
    if "html" in (content_type or "").lower() or "<" in s:
        s = BR_RE.sub("\n", s)
        s = BLOCK_END_RE.sub("\n", s)
        s = TAG_RE.sub("", s)
        s = html.unescape(s)
    s = "\n".join(line.rstrip() for line in s.replace("\r\n", "\n").split("\n"))
    return BLANKS_RE.sub("\n\n", s).strip()


def norm_ws(s):
    return re.sub(r"\s+", " ", s).strip()


def first_customer_text(articles):
    for a in articles:
        if a.get("sender") == "Customer":
            return ((a.get("subject") or "") + "\n" + (a.get("body") or "")).strip()
    return None


def note_body(result):
    p = result["predicted"]
    meta = (f"category: {p['category']}/{p['subcategory']} (conf {p['confidence']})\n"
            f"routing: {p['route_group']} (conf {p['routing_confidence']}) · "
            f"priority: {p['priority']} · signals: {', '.join(result['signals']) or '—'} · "
            f"model: {result['model_version']}")
    if result["action"] == "draft":
        return DRAFT_SUBJECT, result["text"] + META_SEP + meta
    if result["action"] == "refuse":
        return (f"AI refused to draft ({result['refuse_reason']})",
                f"{result['refuse_reason_text']}\nОператор відповідає вручну."
                + META_SEP + meta)
    return ("AI: emotionally charged — routed to a human",
            "Чернетка не генерується за політикою." + META_SEP + meta)


MAX_BACKOFF = 120


def _transient(e):
    """Is this failure worth retrying, or is it a reason to stop?

    Retry: the helpdesk is momentarily unreachable -- a 5xx from nginx while rails is
    busy or restarting, a refused connection, a timeout. Those resolve on their own and
    a watcher must survive them.

    Do NOT retry: 401/403 (wrong credentials) or a bug in our own code. Retrying those
    forever produces a process that looks alive, logs the same line every two minutes,
    and never does any work -- strictly worse than exiting, because nobody investigates
    a running service.
    """
    if isinstance(e, OSError):                     # URLError, timeouts, refused sockets
        return True
    msg = str(e)
    return any(f"HTTP {code}" in msg for code in (500, 502, 503, 504, 408, 429))


def _brief(e):
    """One-line form of an error for a log that scrolls: helpdesk HTML error pages are
    hundreds of characters and drown the surrounding lines."""
    return str(e).split("\n")[0][:80]


def _vanished(e):
    """Api.call signals HTTP errors by raising SystemExit with the status in the
    message (see zammad_seed.Api.call); demo_reset.py already reads it the same way.
    A 404 mid-pass means that one ticket is gone -- anything else is a real failure
    and must still stop the run rather than be swallowed as "vanished"."""
    return "HTTP 404" in str(e)


def pass_triage(hd, data_dir, verbose=True, engine_pool=None, primary_arm="rules"):
    """engine_pool is None for a fixed engine (--engine rules|llm): every ticket uses
    the module-level ENGINE global (set by use_engine()) and is labelled with
    primary_arm, the engine's own name.

    engine_pool is {name: (engine_callable, model_version)} for --engine ab:
    assign_arm() picks per ticket which pool entry plays primary, so the "arm" field
    written to drafts.jsonl actually varies row to row -- that variation is the whole
    point (see the module docstring's ENGINE ALTERNATION section). The pool is built
    once by main(), not per ticket, because constructing the LLM engine pings Ollama.
    """
    customers, orders, kb = load_reference(data_dir)
    engine_names = list(engine_pool) if engine_pool else None
    done = []
    for t in hd.open_tickets():
        try:
            if TRIAGED_TAG in hd.tags(t["id"]):
                continue
            arts = hd.articles(t["id"])
            text = first_customer_text(arts)
            if not text:
                continue
            cust_rec = hd.customer(t["customer_id"])
            cust = customers.get((cust_rec.get("email") or "").lower(), {})
            if not cust:
                cust = {"first_name": cust_rec.get("firstname") or "there",
                        "segment": "regular"}

            if engine_pool:
                arm = assign_arm(t["id"], engine_names)
                engine_fn, _ = engine_pool[arm]
            else:
                arm = primary_arm
                engine_fn = ENGINE

            # measured by the worker, not by the engine: the rules engine reports no latency
            # of its own, and a wall clock stopped in the same place for both is the only
            # way the shadow report can put the two engines in one column
            t0 = time.time()
            r = engine_fn(text, cust, orders, kb, repeat=False)
            elapsed_ms = int((time.time() - t0) * 1000)

            p = r["predicted"]
            hd.set_routing(t["id"], p["route_group"], p["priority"])
            for tag in [f"cat:{p['category']}", f"sub:{p['subcategory']}", TRIAGED_TAG]:
                hd.add_tag(t["id"], tag)
            subject, body = note_body(r)
            hd.post_note(t["id"], subject, body)

            append_jsonl("drafts.jsonl", {
                "ticket_number": t["number"], "zammad_id": t["id"], "created_at": now_iso(),
                "title": t.get("title"), "customer_email": cust_rec.get("email"),
                "customer_name": cust.get("name") or cust_rec.get("firstname"),
                "refuse_reason_text": r["refuse_reason_text"], "latency_ms": elapsed_ms,
                "arm": arm,
                **{k: r[k] for k in ("model_version", "action", "refuse_reason",
                                     "predicted", "entities", "text", "citations")},
            })
            done.append((t["number"], r["action"], p["category"], p["subcategory"]))
            if verbose:
                tag = f"[{arm}] " if engine_pool else ""
                print(f"  {tag}#{t['number']}  {r['action']:<11} {p['category']}/{p['subcategory']}"
                      f"  → {p['route_group']} {p['priority']}")
        except SystemExit as e:
            if not _vanished(e):
                raise
            if verbose:
                print(f"  #{t['number']}  зник під час проходу — пропускаю")
            continue
    return done


def pass_feedback(hd, verbose=True):
    seen = set()
    path = os.path.join(LIVE_DIR, "operator_actions.jsonl")
    if os.path.exists(path):
        seen = {r["zammad_id"] for r in load_jsonl(path)}
    out = []
    for t in hd.open_tickets():
        try:
            if t["id"] in seen or TRIAGED_TAG not in hd.tags(t["id"]):
                continue
            arts = hd.articles(t["id"])
            draft = next((a for a in arts
                          if a.get("internal") and (a.get("subject") or "").startswith("AI draft")), None)
            if not draft:
                continue
            sent = next((a for a in arts
                         if a.get("type") == "email" and not a.get("internal")
                         and a.get("sender") == "Agent" and a["id"] > draft["id"]), None)
            if not sent:
                continue
            draft_text = to_text(draft.get("body"), draft.get("content_type")).split(META_SEP)[0].strip()
            sent_text = to_text(sent.get("body"), sent.get("content_type"))
            ratio = 1 - difflib.SequenceMatcher(None, norm_ws(draft_text),
                                                norm_ws(sent_text)).ratio()
            if ratio < 0.02:
                action = "accepted"
            elif ratio < 0.60:
                action = "edited"
            else:
                action = "rejected"
            row = {"zammad_id": t["id"], "ticket_number": t["number"], "action": action,
                   "edit_ratio": round(ratio, 3), "accepted_by_rule": ratio < 0.20,
                   "decided_at": sent.get("created_at"), "operator": sent.get("created_by_id"),
                   "draft_text": draft_text, "sent_text": (sent.get("body") or "").strip(),
                   "diff": "\n".join(difflib.unified_diff(
                       draft_text.splitlines(), sent_text.splitlines(),
                       fromfile="draft", tofile="sent", lineterm=""))}
            append_jsonl("operator_actions.jsonl", row)
            out.append(row)
            if verbose:
                print(f"  #{t['number']}  {action:<9} правок {ratio:.0%}"
                      f"  {'(рахується прийнятою)' if row['accepted_by_rule'] else ''}")
        except SystemExit as e:
            if not _vanished(e):
                raise
            if verbose:
                print(f"  #{t['number']}  зник під час проходу — пропускаю")
            continue
    return out


def pass_shadow(hd, data_dir, shadow_spec, verbose=True):
    """SHADOW MODE: re-triage already-triaged tickets with a second engine, for
    comparison only.

    # SHADOW CONTRACT — read this before touching this function.
    # pass_shadow must NEVER call hd.set_routing, hd.add_tag, hd.post_note or
    # hd.send_reply. It only reads (hd.tags, hd.articles, hd.customer) and appends
    # to data/live/shadow.jsonl. If a change here needs one of those write calls,
    # it does not belong in this function — it belongs in pass_triage.
    # This is what makes the shadow engine physically incapable of breaking, slowing
    # down or otherwise touching the operator-facing ticket.

    Only tickets pass_triage already handled (tagged tp:triaged) are eligible — shadow
    mode measures "what would the OTHER engine have said", so it needs the primary's
    verdict to exist first. Idempotency mirrors pass_feedback: skip (zammad_id, engine)
    pairs already written, keyed by engine so re-running with a different
    --shadow-engine later adds new rows instead of being silently skipped.

    shadow_spec picks the shadow engine, per ticket:
      {"mode": "fixed", "name": <engine name>, "engine": <callable>, "version": <str>}
          every ticket gets the same shadow engine -- what --engine rules|llm uses.
      {"mode": "complement", "pool": {name: (callable, version), ...}}
          --engine ab: the shadow for a ticket is whichever pool engine was NOT primary
          for that ticket (complement_arm()), so the shadow slot rotates too and every
          ticket ends up with both engines' drafts even though only one was ever posted
          to Zammad. A primary drafted before the `arm` field existed can't be
          complemented (we don't know what it was primary against), so it's skipped --
          same "nothing to compare against" treatment as a missing primary altogether.
    """
    customers, orders, kb = load_reference(data_dir)

    drafts_path = os.path.join(LIVE_DIR, "drafts.jsonl")
    drafts_by_id = {}
    if os.path.exists(drafts_path):
        for d in load_jsonl(drafts_path):
            drafts_by_id[d["zammad_id"]] = d           # last triage record wins

    seen = set()
    shadow_path = os.path.join(LIVE_DIR, "shadow.jsonl")
    if os.path.exists(shadow_path):
        seen = {(r["zammad_id"], r["engine"]) for r in load_jsonl(shadow_path)}

    out = []
    for t in hd.open_tickets():
        try:
            if TRIAGED_TAG not in hd.tags(t["id"]):
                continue
            primary = drafts_by_id.get(t["id"])
            if not primary:
                # triaged before drafts.jsonl existed, or by a run that predates this
                # feature — nothing to compare against, so nothing useful to record
                continue
            primary_arm = primary.get("arm")

            if shadow_spec["mode"] == "complement":
                pool = shadow_spec["pool"]
                if not primary_arm or primary_arm not in pool:
                    continue
                shadow_arm = complement_arm(primary_arm, list(pool))
                shadow_engine, shadow_version = pool[shadow_arm]
            else:
                shadow_arm, shadow_engine, shadow_version = (
                    shadow_spec["name"], shadow_spec["engine"], shadow_spec["version"])

            if (t["id"], shadow_version) in seen:
                continue
            arts = hd.articles(t["id"])
            text = first_customer_text(arts)
            if not text:
                continue
            cust_rec = hd.customer(t["customer_id"])
            cust = customers.get((cust_rec.get("email") or "").lower(), {})
            if not cust:
                cust = {"first_name": cust_rec.get("firstname") or "there",
                        "segment": "regular"}

            row = {"zammad_id": t["id"], "ticket_number": t["number"], "created_at": now_iso(),
                   "engine": shadow_version, "arm": shadow_arm,
                   "primary_engine": primary.get("model_version"), "primary_arm": primary_arm,
                   "error": None}
            try:
                t0 = time.time()
                r = shadow_engine(text, cust, orders, kb, repeat=False)
                # same wall clock as pass_triage, so the two columns are comparable
                row["latency_ms"] = int((time.time() - t0) * 1000)
                row.update({k: r[k] for k in ("action", "refuse_reason", "predicted",
                                              "entities", "text", "citations")})
            except Exception as e:
                # a shadow failure is data (the shadow engine has a bug/timeout on this
                # ticket), never a crash -- the operator path already finished long ago
                row["error"] = f"{type(e).__name__}: {e}"[:300]

            append_jsonl("shadow.jsonl", row)
            out.append(row)
            if verbose:
                if row["error"]:
                    print(f"  #{t['number']}  ПОМИЛКА  {row['error']}")
                else:
                    p = row["predicted"]
                    mark = "=" if p["category"] == primary["predicted"]["category"] else "≠"
                    print(f"  #{t['number']}  {row['action']:<11} {p['category']}/{p['subcategory']}"
                          f"  {mark} основний: {primary['predicted']['category']}"
                          f"/{primary['predicted']['subcategory']}")
        except SystemExit as e:
            if not _vanished(e):
                raise
            if verbose:
                print(f"  #{t['number']}  зник під час проходу — пропускаю")
            continue
    return out


def run_once(hd, data_dir, phase, shadow=None, verbose=True, engine_pool=None,
             primary_arm="rules"):
    """One sweep. Returns (triaged, feedback, shadowed) counts.

    shadow, when given, is a shadow_spec dict for pass_shadow (see its docstring) —
    kept separate from the module-level ENGINE/MODEL_VERSION the primary passes use.
    engine_pool/primary_arm are pass_triage's --engine ab plumbing, see its docstring.
    """
    triaged = feedback = shadowed = 0
    if phase in ("triage", "both", "all"):
        if verbose:
            label = f"A/B: {', '.join(engine_pool)}" if engine_pool else MODEL_VERSION
            print(f"Тріаж ({label}):")
        triaged = len(pass_triage(hd, data_dir, verbose=verbose, engine_pool=engine_pool,
                                  primary_arm=primary_arm))
        if verbose:
            print(f"  оброблено: {triaged}")
    if phase in ("feedback", "both", "all"):
        if verbose:
            print("Зворотний звʼязок операторів (FR-7):")
        feedback = len(pass_feedback(hd, verbose=verbose))
        if verbose:
            print(f"  нових подій: {feedback}")
    if phase in ("shadow", "all") and shadow:
        if verbose:
            label = "complement (по черзі протилежний до основного)" \
                if shadow["mode"] == "complement" else shadow["version"]
            print(f"Тіньовий тріаж ({label}, мовчки, нічого не пише в Zammad):")
        shadowed = len(pass_shadow(hd, data_dir, shadow, verbose=verbose))
        if verbose:
            print(f"  оброблено: {shadowed}")
    return triaged, feedback, shadowed


def watch(hd, data_dir, phase, every, shadow=None, engine_pool=None, primary_arm="rules"):
    """Poll forever so the operator can just work in the Zammad UI.

    All passes are idempotent (tag check / already-seen check), so re-running them
    every few seconds costs nothing and never double-writes.

    Every line below flushes explicitly. A watcher is normally left running for hours
    with its output piped to a log or a pane, and Python block-buffers stdout when it is
    not attached to a terminal -- so the "new operator action" line someone is sitting
    and waiting for can stay in the buffer long after the event. A working watcher that
    prints nothing is indistinguishable from a hung one, which is the failure mode this
    avoids. Run interactively it makes no difference; that is exactly why it is easy to
    miss.
    """
    print(f"Нагляд за {hd.api.base}: кожні {every} с, фази: {phase}. Ctrl+C — зупинити.\n", flush=True)
    backoff = every
    try:
        while True:
            try:
                t, f, s = run_once(hd, data_dir, phase, shadow=shadow, verbose=False,
                                   engine_pool=engine_pool, primary_arm=primary_arm)
            except (SystemExit, OSError) as e:
                if not _transient(e):
                    raise
                # The helpdesk went away for a moment -- a 502 while nginx waits on a
                # busy rails, a restart, a network blip. A watcher is meant to outlive
                # those: dying on the first one turns a 20-second outage into a silently
                # stopped pipeline that nobody notices until the data is missing. Back
                # off so a struggling server is not hammered, and keep going.
                print(f"  [{now_iso()[11:19]}] хелпдеск недоступний ({_brief(e)}) — "
                      f"повтор через {backoff} с", flush=True)
                time.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)
                continue
            backoff = every                       # recovered: back to normal cadence
            if t or f or s:
                stamp = now_iso()[11:19]
                if t:
                    print(f"  [{stamp}] нових чернеток: {t}", flush=True)
                if f:
                    print(f"  [{stamp}] нових дій оператора: {f}", flush=True)
                if s:
                    print(f"  [{stamp}] нових тіньових прогонів: {s}", flush=True)
            time.sleep(every)
    except KeyboardInterrupt:
        print("\nЗупинено.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--pass", dest="phase", default="both",
                    choices=["triage", "feedback", "shadow", "both", "all"],
                    help="both = triage+feedback (default); all = triage+feedback+shadow. "
                         "shadow is opt-in, not folded into 'both', because it costs a "
                         "second engine's worth of model time")
    ap.add_argument("--engine", default="rules", choices=["rules", "llm", "ab"],
                    help="rules = triage.py (без моделі), llm = triage_llm.py (Ollama), "
                         "ab = обидва по черзі за ticket_id (--ab-engines) -- справжній "
                         "A/B, без якого тіньовий контрфакт нечесний (див. докстрінг "
                         "модуля, ENGINE ALTERNATION)")
    ap.add_argument("--ab-engines", dest="ab_engines", default="rules,llm",
                    help="пул двигунів для --engine ab, через кому, у порядку "
                         "призначення арм (assign_arm: zammad_id %% len(пул))")
    ap.add_argument("--shadow-engine", dest="shadow_engine",
                    choices=["rules", "llm", "complement"], default=None,
                    help="двигун для --pass shadow/all. За замовчуванням -- протилежний "
                         "до --engine (порівнювати двигун сам із собою немає сенсу); під "
                         "--engine ab за замовчуванням complement (щоразу протилежний "
                         "до того, хто був основним для цього конкретного тікета)")
    ap.add_argument("--model", help="назва моделі для --engine/--shadow-engine llm")
    ap.add_argument("--llm-host", dest="llm_host", help="адреса Ollama")
    ap.add_argument("--watch", action="store_true",
                    help="не виходити, а опитувати Zammad по колу")
    ap.add_argument("--every", type=int, default=5, help="інтервал нагляду, секунд")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    engine_pool = None
    if args.engine == "ab":
        ab_names = [n.strip() for n in args.ab_engines.split(",") if n.strip()]
        for n in ab_names:
            if n not in ("rules", "llm"):
                raise SystemExit(f"--ab-engines: невідомий двигун {n!r} (rules|llm)")
        if len(set(ab_names)) < 2:
            raise SystemExit("--ab-engines потребує щонайменше двох різних двигунів "
                             "для A/B.")
        # built once, up front: constructing the llm engine pings Ollama, and doing
        # that per ticket would be both slow and pointless (see build_engine)
        engine_pool = {name: build_engine(name, args.llm_host, args.model)
                       for name in ab_names}
        print("Пул A/B:")
        for name, (_, ver) in engine_pool.items():
            print(f"  {name}: {ver}")
        print()
    else:
        version = use_engine(args.engine, args.llm_host, args.model)
        print(f"Двигун: {version}\n")

    shadow = None
    if args.phase in ("shadow", "all"):
        shadow_name = resolve_shadow_engine(args.engine, args.shadow_engine)
        if shadow_name == "complement":
            shadow = {"mode": "complement", "pool": engine_pool}
            print("Тіньовий двигун: complement (по черзі протилежний до основного)\n")
        else:
            shadow_fn, shadow_version = build_engine(shadow_name, args.llm_host, args.model)
            print(f"Тіньовий двигун: {shadow_version}\n")
            shadow = {"mode": "fixed", "name": shadow_name, "engine": shadow_fn,
                     "version": shadow_version}

    hd = Helpdesk(Api(args.url, args.login, args.password))
    if args.watch:
        watch(hd, args.data, args.phase, args.every, shadow=shadow,
             engine_pool=engine_pool, primary_arm=args.engine)
    else:
        run_once(hd, args.data, args.phase, shadow=shadow, engine_pool=engine_pool,
                primary_arm=args.engine)


if __name__ == "__main__":
    main()
