"""Local demo server: static frontend + JSON API over the generated dataset.

Zero dependencies: ThreadingHTTPServer from stdlib, all data loaded in memory.
Run: python -m datagen serve --data data --port 8765
"""

import difflib
import json
import os
import statistics
import sys
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# The live board's shadow counterfactual (Store.live() below) needs to grade a shadow
# draft against what the operator actually sent, exactly the way zammad_worker.py does
# it for the primary draft -- reusing to_text/norm_ws here instead of reimplementing
# them is what keeps "edit_ratio" meaning the same thing everywhere it's shown.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from zammad_worker import norm_ws, to_text            # noqa: E402

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _load(path):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _load_soft(path):
    """Like _load, but a missing or half-written file is simply 'nothing yet'.

    The live store is appended to by the Zammad worker while the server is running,
    so a truncated last line is a normal race, not an error.
    """
    if not os.path.isfile(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def _mean(xs):
    return statistics.fmean(xs) if xs else 0.0


def _p(xs, q):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[int(q * (len(s) - 1))]


class Store:
    def __init__(self, data_dir):
        self.dir = data_dir
        with open(os.path.join(data_dir, "manifest.json"), "r", encoding="utf-8") as f:
            self.manifest = json.load(f)
        self.cfg = self.manifest["config"]

        self.tickets = {}
        self.ticket_list = {"baseline": [], "pilot": []}
        self.golds = {}
        self.ops = {}
        for phase in ("baseline", "pilot"):
            for t in _load(os.path.join(data_dir, phase, "tickets.jsonl")):
                self.tickets[t["ticket_id"]] = t
                self.ticket_list[phase].append(t["ticket_id"])
            for g in _load(os.path.join(data_dir, phase, "gold_labels.jsonl")):
                self.golds[g["ticket_id"]] = g
            for o in _load(os.path.join(data_dir, phase, "ops_log.jsonl")):
                self.ops[o["ticket_id"]] = o
        for phase in self.ticket_list:
            self.ticket_list[phase].sort(key=lambda tid: self.tickets[tid]["created_at"],
                                         reverse=True)

        self.drafts = {}
        for d in _load(os.path.join(data_dir, "pilot", "drafts.jsonl")):
            self.drafts[d["ticket_id"]] = d
        self.actions = {}
        for a in _load(os.path.join(data_dir, "pilot", "operator_actions.jsonl")):
            self.actions[a["ticket_id"]] = a

        self.customers = {c["customer_id"]: c
                          for c in _load(os.path.join(data_dir, "reference", "customers.jsonl"))}
        self.orders_by_cust = {}
        for o in _load(os.path.join(data_dir, "reference", "orders.jsonl")):
            self.orders_by_cust.setdefault(o["customer_id"], []).append(o)
        self.kb = _load(os.path.join(data_dir, "reference", "kb_articles.jsonl"))
        self.kb_by_id = {a["kb_id"]: a for a in self.kb}
        self.operators = {o["operator_id"]: o
                          for o in _load(os.path.join(data_dir, "reference", "operators.jsonl"))}
        self._summary = None

    # ---------------------------------------------------------------- summary
    def summary(self):
        if self._summary:
            return self._summary
        base_ops = [self.ops[tid] for tid in self.ticket_list["baseline"]]
        pil_ops = [self.ops[tid] for tid in self.ticket_list["pilot"]]

        def ops_stats(rows):
            csat = [r["csat"] for r in rows if r["csat"] is not None]
            return {
                "n": len(rows),
                "aht": round(_mean([r["aht_minutes"] for r in rows]), 1),
                "search": round(_mean([r["search_minutes"] for r in rows]), 1),
                "frt_h": round(_mean([r["frt_minutes"] for r in rows]) / 60, 2),
                "misroute": round(_mean([1.0 if r["misrouted"] else 0.0 for r in rows]), 4),
                "escalation": round(_mean([1.0 if r["escalated_l2"] else 0.0 for r in rows]), 4),
                "csat": round(_mean(csat), 2),
            }

        baseline = ops_stats(base_ops)
        baseline["per_month"] = round(len(base_ops) / max(1, self.cfg["baseline_months"]))
        pilot = {arm: ops_stats([r for r in pil_ops if r["arm"] == arm])
                 for arm in ("exp", "ctrl", "none")}

        dl = list(self.drafts.values())
        drafted = [d for d in dl if d["action"] == "draft"]
        refused = [d for d in dl if d["action"] == "refuse"]
        acts = list(self.actions.values())
        errors = [d for d in drafted if d["_sim"]["factual_error"]]
        audit = [a for a in acts if a["_sim"]["audit_flag"]]
        lat = [d["latency_ms"] for d in drafted]
        reasons = {}
        for d in refused:
            reasons[d["refuse_reason"]] = reasons.get(d["refuse_reason"], 0) + 1

        acc_rule = _mean([1.0 if a["accepted_by_rule"] else 0.0 for a in acts])
        cost_mean = _mean([d["cost_usd"] for d in dl])
        human_cost = baseline["aht"] / 60 * self.cfg["human_hour_cost_usd"]

        pilot_start = date.fromisoformat(self.cfg["pilot_start"])
        weeks = self.cfg["pilot_weeks"]
        weekly = [{"week": i + 1, "n": 0, "ok": 0} for i in range(weeks)]
        for a in acts:
            t = self.tickets[a["ticket_id"]]
            d0 = datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%S").date()
            w = min(max((d0 - pilot_start).days // 7, 0), weeks - 1)
            weekly[w]["n"] += 1
            weekly[w]["ok"] += 1 if a["accepted_by_rule"] else 0
        for w in weekly:
            w["rate"] = round(w["ok"] / w["n"], 4) if w["n"] else 0.0

        bins = [{"x0": round(0.3 + i * 0.05, 2), "n": 0} for i in range(14)]
        for d in drafted:
            c = d["predicted"]["confidence"]
            i = min(int((c - 0.3) / 0.05), 13)
            if i >= 0:
                bins[i]["n"] += 1

        cats = {}
        for tid in self.ticket_list["pilot"]:
            g = self.golds[tid]
            cats[g["category"]] = cats.get(g["category"], 0) + 1

        exp = pilot["exp"]
        routing_acc = 1 - exp["misroute"]
        cost_share = cost_mean / human_cost if human_cost else 0
        targets = [
            {"name": "AHT ≤ 19 хв (exp)", "value": f"{exp['aht']:.1f} хв",
             "ok": exp["aht"] <= 19},
            {"name": "Прийнятих чернеток ≥ 55%", "value": f"{acc_rule * 100:.1f}%",
             "ok": acc_rule >= 0.55},
            {"name": "Точність маршрутизації ≥ 94%", "value": f"{routing_acc * 100:.1f}%",
             "ok": routing_acc >= 0.94},
            {"name": "Вартість ≤ 1.5% людської", "value": f"{cost_share * 100:.2f}%",
             "ok": cost_share <= 0.015},
            {"name": "CSAT не гірше (Δ ≥ −0.05)",
             "value": f"exp {exp['csat']:.2f} vs ctrl {pilot['ctrl']['csat']:.2f}",
             "ok": exp["csat"] >= pilot["ctrl"]["csat"] - 0.05},
            {"name": "Ескалації не зросли",
             "value": f"exp {exp['escalation'] * 100:.1f}% vs ctrl {pilot['ctrl']['escalation'] * 100:.1f}%",
             "ok": exp["escalation"] <= pilot["ctrl"]["escalation"] + 0.01},
        ]

        self._summary = {
            "meta": {"seed": self.manifest["seed"],
                     "generated_at": self.manifest["generated_at"],
                     "pilot_start": self.cfg["pilot_start"],
                     "pilot_weeks": weeks,
                     "baseline_months": self.cfg["baseline_months"],
                     "tickets_baseline": len(base_ops),
                     "tickets_pilot": len(pil_ops)},
            "baseline": baseline,
            "pilot": pilot,
            "drafts": {"total": len(dl), "draft": len(drafted), "refuse": len(refused),
                       "route_human": len(dl) - len(drafted) - len(refused),
                       "refusal_reasons": reasons,
                       "latency_p50": round(_p(lat, 0.5)), "latency_p95": round(_p(lat, 0.95)),
                       "errors": len(errors), "audit_flags": len(audit),
                       "cost_mean": round(cost_mean, 4), "human_cost": round(human_cost, 2),
                       "cost_share": round(cost_share, 5)},
            "actions": {"n": len(acts),
                        "accepted": sum(1 for a in acts if a["action"] == "accepted"),
                        "edited": sum(1 for a in acts if a["action"] == "edited"),
                        "rejected": sum(1 for a in acts if a["action"] == "rejected"),
                        "accept_rule_rate": round(acc_rule, 4)},
            "weekly": weekly,
            "confidence_hist": bins,
            "categories": cats,
            "targets": targets,
        }
        return self._summary

    # ---------------------------------------------------------------- queue
    def queue(self, params):
        phase = params.get("phase", ["pilot"])[0]
        if phase not in self.ticket_list:
            phase = "pilot"
        cat = params.get("cat", [""])[0]
        status = params.get("st", [""])[0]
        q = params.get("q", [""])[0].lower().strip()
        page = max(1, int(params.get("page", ["1"])[0]))
        size = min(100, int(params.get("size", ["25"])[0]))

        rows = []
        for tid in self.ticket_list[phase]:
            t, g = self.tickets[tid], self.golds[tid]
            op = self.ops.get(tid, {})
            assist = op.get("assist", "none")
            if cat and g["category"] != cat:
                continue
            if status and assist != status:
                continue
            if q:
                cust = self.customers.get(t["customer_id"], {})
                hay = " ".join([tid, t.get("subject") or "", t["body"],
                                cust.get("name", "")]).lower()
                if q not in hay:
                    continue
            rows.append((tid, t, g, op, assist))

        total = len(rows)
        rows = rows[(page - 1) * size: page * size]
        out = []
        for tid, t, g, op, assist in rows:
            cust = self.customers.get(t["customer_id"], {})
            d = self.drafts.get(tid)
            snippet = (t.get("subject") or t["body"].replace("\n", " "))[:96]
            out.append({
                "ticket_id": tid, "created_at": t["created_at"], "channel": t["channel"],
                "customer": cust.get("name", t["customer_id"]),
                "vip": cust.get("segment") == "vip",
                "snippet": snippet,
                "category": (d["predicted"]["category"] if d else g["category"]),
                "predicted": bool(d),
                "priority": g["priority"], "signals": g["signals"],
                "arm": op.get("arm", "none"), "assist": assist,
            })
        return {"total": total, "page": page, "size": size, "phase": phase, "rows": out}

    # ---------------------------------------------------------------- detail
    def ticket(self, tid):
        t = self.tickets.get(tid)
        if not t:
            return None
        g = self.golds[tid]
        op = self.ops.get(tid)
        cust = self.customers.get(t["customer_id"], {})
        orders = sorted(self.orders_by_cust.get(t["customer_id"], []),
                        key=lambda o: o["order_date"], reverse=True)[:8]
        prior = []
        for pid in t["prior_ticket_ids"]:
            pt = self.tickets.get(pid)
            if pt:
                prior.append({"ticket_id": pid, "created_at": pt["created_at"],
                              "snippet": (pt.get("subject") or pt["body"])[:80]})
        operator = self.operators.get(op["operator_id"]) if op else None
        return {"ticket": t, "gold": g, "ops": op, "customer": cust, "orders": orders,
                "prior": prior, "draft": self.drafts.get(tid),
                "action": self.actions.get(tid), "operator": operator}

    # ------------------------------------------------------------------ live
    def live(self):
        """The real Zammad flow, read fresh on every request.

        data/live is append-only and grows while an operator works, so nothing here
        is cached: the files hold a handful of rows and the board must never show a
        stale verdict. Each draft is joined with the operator's decision, if any, and
        (when shadow mode has run) the shadow engine's verdict on the same ticket --
        see zammad_worker.pass_shadow for how that row gets there and why it can never
        be anything but read-only with respect to Zammad itself.
        """
        live_dir = os.path.join(self.dir, "live")
        drafts = _load_soft(os.path.join(live_dir, "drafts.jsonl"))
        actions = _load_soft(os.path.join(live_dir, "operator_actions.jsonl"))
        shadow = _load_soft(os.path.join(live_dir, "shadow.jsonl"))
        by_ticket = {a["zammad_id"]: a for a in actions}   # last decision wins
        shadow_by_ticket = {s["zammad_id"]: s for s in shadow}   # last shadow run wins

        rows = []
        for d in drafts:
            fb = by_ticket.get(d["zammad_id"])
            s = shadow_by_ticket.get(d["zammad_id"])
            if s and not s.get("error") and s.get("action") == "draft" and s.get("text") \
                    and fb and fb.get("sent_text"):
                # same edit_ratio formula pass_feedback uses for the primary draft, so
                # the two numbers the frontend shows side by side mean the same thing
                s_ratio = 1 - difflib.SequenceMatcher(
                    None, norm_ws(to_text(s["text"])),
                    norm_ws(to_text(fb["sent_text"]))).ratio()
                s = {**s, "edit_ratio": round(s_ratio, 3)}
            # `arm` is the engine ALTERNATION label from --engine ab (zammad_worker.
            # assign_arm) -- rows written by a fixed --engine run predate the field and
            # simply have none, which the frontend chip renders as "—" rather than
            # crashing on a missing key.
            rows.append({**d, "arm": d.get("arm"), "feedback": fb, "shadow": s})
        rows.sort(key=lambda r: r.get("zammad_id", 0), reverse=True)

        drafted = [r for r in rows if r["action"] == "draft"]
        answered = [r for r in drafted if r["feedback"]]
        counts = {"accepted": 0, "edited": 0, "rejected": 0}
        for r in answered:
            counts[r["feedback"]["action"]] = counts.get(r["feedback"]["action"], 0) + 1
        # the brief counts "< 20% edited" as accepted too (section 1.4)
        by_rule = [r for r in answered if r["feedback"]["accepted_by_rule"]]

        # ---- shadow aggregates: agreement + counterfactual, both best-effort -------
        # (a ticket can have a shadow row that errored out, or no shadow row at all --
        # both are simply excluded rather than treated as a disagreement/loss)
        shadow_ok = [r for r in rows if r["shadow"] and not r["shadow"].get("error")]
        action_agree = [1.0 if r["action"] == r["shadow"]["action"] else 0.0
                        for r in shadow_ok]

        wins_primary = wins_shadow = ties = 0
        for r in answered:
            s = r["shadow"]
            if not s or "edit_ratio" not in s:
                continue
            p_ratio, s_ratio = r["feedback"]["edit_ratio"], s["edit_ratio"]
            if s_ratio < p_ratio:
                wins_shadow += 1
            elif p_ratio < s_ratio:
                wins_primary += 1
            else:
                ties += 1
        counterfactual_n = wins_primary + wins_shadow + ties

        # ---- per-arm aggregates: --engine ab's actual A/B (see eval_shadow.py's new
        # "A/B" section for the full version with refusal rate/medians) -- n, mean
        # edit_ratio and accepted rate for whichever engine was PRIMARY on each ticket.
        # Rows from a fixed --engine run have no `arm` and are simply excluded, not
        # bucketed under some fake "unknown" arm.
        arm_names = sorted({r["arm"] for r in rows if r.get("arm")})
        arms = {}
        for arm in arm_names:
            arm_answered = [r for r in answered if r["arm"] == arm]
            arm_by_rule = sum(1 for r in arm_answered if r["feedback"]["accepted_by_rule"])
            arms[arm] = {
                "n": len(arm_answered),
                "mean_edit_ratio": _mean([r["feedback"]["edit_ratio"] for r in arm_answered]),
                "accept_rate": arm_by_rule / len(arm_answered) if arm_answered else 0.0,
            }

        summary = {
            "tickets": len(rows),
            "drafted": len(drafted),
            "refused": sum(1 for r in rows if r["action"] == "refuse"),
            "routed_human": sum(1 for r in rows if r["action"] == "route_human"),
            "answered": len(answered),
            "pending": len(drafted) - len(answered),
            "counts": counts,
            "untouched_rate": counts["accepted"] / len(answered) if answered else 0.0,
            "accept_rate": len(by_rule) / len(answered) if answered else 0.0,
            "mean_edit_ratio": _mean([r["feedback"]["edit_ratio"] for r in answered]),
            "model_version": rows[0]["model_version"] if rows else None,
            "arms": arms,
            "shadow": {
                "engine": shadow[-1]["engine"] if shadow else None,
                "tickets": len(shadow_by_ticket),
                "comparable": len(shadow_ok),
                "action_agree_rate": _mean(action_agree),
                "counterfactual_n": counterfactual_n,
                "wins_primary": wins_primary,
                "wins_shadow": wins_shadow,
                "ties": ties,
            },
        }
        return {"rows": rows, "summary": summary}


def make_handler(store, frontend_dir):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", MIME[".json"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlparse(self.path)
            path = url.path
            try:
                if path.startswith("/api/"):
                    return self._api(path, parse_qs(url.query))
                return self._static(path)
            except (ConnectionAbortedError, BrokenPipeError):
                pass
            except Exception as e:  # keep the demo server alive
                try:
                    self._json({"error": str(e)}, 500)
                except Exception:
                    pass

        def _api(self, path, params):
            if path == "/api/summary":
                return self._json(store.summary())
            if path == "/api/live":
                return self._json(store.live())
            if path == "/api/tickets":
                return self._json(store.queue(params))
            if path.startswith("/api/ticket/"):
                data = store.ticket(path.rsplit("/", 1)[1])
                return self._json(data) if data else self._json({"error": "not found"}, 404)
            if path == "/api/kb":
                return self._json({"articles": store.kb})
            if path.startswith("/api/kb/"):
                a = store.kb_by_id.get(path.rsplit("/", 1)[1])
                return self._json(a) if a else self._json({"error": "not found"}, 404)
            return self._json({"error": "unknown endpoint"}, 404)

        def _static(self, path):
            if path == "/":
                path = "/index.html"
            name = os.path.normpath(path.lstrip("/"))
            if name.startswith("..") or os.path.isabs(name):
                self.send_error(403)
                return
            full = os.path.join(frontend_dir, name)
            if not os.path.isfile(full):
                full = os.path.join(frontend_dir, "index.html")  # SPA fallback
            ext = os.path.splitext(full)[1].lower()
            with open(full, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(data_dir, port):
    frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "frontend")
    store = Store(data_dir)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store, frontend_dir))
    print(f"TicketPilot demo: http://127.0.0.1:{port}  (data: {data_dir}, "
          f"тікетів: {len(store.tickets)})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
