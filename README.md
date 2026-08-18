# TicketPilot — synthetic data generator for support triage and drafting

A data generator and working harness for an AI triage-and-drafting system in customer
support (the project brief lives in [docs/BRIEF.md](docs/BRIEF.md)).
It builds a **complete slice of a world** for the TechNova online store: customers,
orders, a knowledge base, English-language tickets with gold annotations, and
operational logs for both "before" (baseline) and "after" (a pilot with drafts,
operator actions and hidden ground truth for audits).

> Data language: by the project owner's decision every ticket is **English only**
> (this also matches the public datasets listed in brief section 1.9 — all English).
> Brief requirement 1.6 about Ukrainian + Russian is deliberately not reproduced in
> this generation; the `language` field is kept in the schema (always `"en"`), so the
> language layer can be reintroduced without changing any consumer.

Everything is plain Python 3.10+ with no dependencies. Generation is fully
deterministic given a seed.

## One-click launch

Two desktop shortcuts, both pointing at [scripts/start.ps1](scripts/start.ps1):

| Shortcut | What it does |
|---|---|
| 🔵 **Run TicketPilot** | menu: demo dashboard, Zammad, dataset regeneration, report, stop everything |
| 🟠 **Ticket system (Zammad)** | brings up Docker + Zammad + Mailpit and opens the helpdesk |

The launcher handles the chores: generates the dataset if it is missing, starts Docker
Desktop and waits for it, refuses to start a second server on a busy port, and shows
port status. Services start in separate labelled windows — closing a window stops that
service.

Recreate the shortcuts (after moving the project to another folder or machine):

```bash
powershell -File scripts/make_shortcut.ps1
```

Icons are generated from scratch by `scripts/make_icon.py` (no dependencies).
Without the menu: `powershell -File scripts\start.ps1 -Action all|panel|zammad|regen|report|stop|check`.

## Quick start

```bash
python -m datagen generate --out data --seed 42
python -m datagen report --data data
python -m datagen sample --data data --phase pilot -n 5
python -m datagen serve --data data --port 8765
python -m unittest discover -s tests
```

`report` recomputes the brief's metrics over the generated files and checks them
against the targets (sections 1.1 and 1.4): baseline AHT ≈ 26 min (of which ≈ 9 min is
information lookup), FRT ≈ 4.5 h, misrouting ≈ 18%; on the pilot's exp arm AHT ≤ 19,
accepted drafts ≥ 55%, routing ≥ 94%, cost ≤ 1.5% of the human alternative.

## Frontend (demo UI)

`python -m datagen serve` starts a local demo UI at
[http://127.0.0.1:8765](http://127.0.0.1:8765) — no dependencies, no build step: a
stdlib server ([server.py](datagen/server.py)) serves a JSON API over the generated
files, and [frontend/](frontend/) is a static vanilla-JS SPA.

Four screens:

- **Metrics dashboard (FR-8)** — the support lead's view: KPIs against the brief's
  targets, AHT by A/B group, the draft-acceptance curve by week, classifier confidence
  distribution, refusal reasons, the anti-metric, p95 latency, cost versus the human
  alternative, and the acceptance-criteria checklist (1.7).
- **Live flow** — the real Zammad stream: what the add-on proposed versus what the
  operator actually sent. See "Manual flow" below.
- **Ticket queue** — the operator's workplace: filters by phase/category/AI status plus
  search; the ticket card shows the message, the customer with order history, the
  operational log, the AI panel (classification and entities with confidences), the
  draft with KB citations (FR-5), a refusal with its reason (FR-6), and the operator's
  action with a real diff of their edits (FR-7).
- **Knowledge base** — articles with update dates (the stale ones are visible at a glance).

The **`_sim`** toggle in the sidebar reveals the simulation's hidden truth: gold labels,
entity highlighting in the text, factual errors in drafts, the ANTI-METRIC and
contradictory KB articles. No such layer exists in a real system — it is there for the
demo and for building evals.

API: `/api/summary`, `/api/live`, `/api/tickets?phase=&cat=&st=&q=&page=`,
`/api/ticket/{id}`, `/api/kb`, `/api/kb/{id}`.

## Zammad sandbox (a real helpdesk, "option B")

Next to the synthetic helpdesk you can bring up a real one: the official Zammad stack
plus our override with **Mailpit** (a local mail trap — no message ever leaves the
machine, which matters because the synthetic customers' addresses are made up).

The stack itself is not part of this repository — it carries its own git history.
Setting it up from scratch:

```bash
git clone https://github.com/zammad/zammad-docker-compose.git
cp sandbox/docker-compose.override.yml zammad-docker-compose/
cp zammad-docker-compose/.env.dist zammad-docker-compose/.env
# add AUTOWIZARD_JSON to .env — see "Sandbox credentials" below
cd zammad-docker-compose && docker compose up -d
```

Our [sandbox/docker-compose.override.yml](sandbox/docker-compose.override.yml) adds two
Mailpit containers: one catches outgoing mail, the other plays the inbound mailbox that
Zammad polls over POP3. Together they close the mail loop without touching the internet.

After the first start, configure the mail channels once:

```bash
docker exec -i zammad-docker-compose-zammad-railsserver-1 \
  bundle exec rails runner - < scripts/zammad_mailpit_setup.rb
```

| What | Where |
|---|---|
| Zammad | http://localhost:8080 (login and password come from `AUTOWIZARD_JSON`, see below) |
| Outgoing mail (replies, notifications) | http://localhost:8025 |
| The channel's inbound mailbox (empty POP3) | http://localhost:8026 |
| Injecting "customer emails" | SMTP `localhost:2525` → Zammad turns them into tickets |

### Sandbox credentials

They are **not** in this repository, on purpose. The single source of truth is the
`AUTOWIZARD_JSON` variable in `zammad-docker-compose/.env`: base64 of the JSON that
Zammad uses to create the admin on first boot. That file is gitignored.

Inspect what is currently there:

```bash
grep AUTOWIZARD_JSON zammad-docker-compose/.env | cut -d= -f2 | base64 -d
```

To create your own (fresh deployment), base64-encode this JSON and put it in `.env`:

```json
{
  "TextModuleLocale": { "Locale": "en-us" },
  "Users": [{ "login": "admin@technova.test", "firstname": "TicketPilot",
              "lastname": "Admin", "email": "admin@technova.test",
              "password": "<your password>", "roles": ["Admin", "Agent"] }],
  "Settings": [{ "name": "product_name", "value": "TechNova Support" }],
  "Organizations": [{ "name": "TechNova" }]
}
```

The launcher [start.ps1](scripts/start.ps1) reads the password from there itself, so the
menu never asks for it. Override with the `TP_ZAMMAD_LOGIN` / `TP_ZAMMAD_PASS`
environment variables. The Python scripts take `--login` / `--password` explicitly.

Integration scripts (the seed of a future `ZammadAdapter`):

- `scripts/zammad_seed.py` — creates the L1-* groups and agent permissions, then loads
  synthetic tickets through the REST API (customers are auto-created by email);
- `scripts/zammad_push_drafts.py` — attaches AI results from `drafts.jsonl` to tickets as
  internal notes: a draft with sources, a refusal with its reason, or route_human;
- `scripts/zammad_mailpit_setup.rb` — configures the mail channels against Mailpit (run
  through `rails runner` inside the railsserver container; idempotent).

## End-to-end scenario (e2e)

The full chain against the live stack — menu item **4** in the launcher, or:

```bash
python scripts/e2e_demo.py --login admin@technova.test --password '<password>'
```

What happens (every step is printed to the console):

1. A "customer" sends an email over SMTP into the local trap (`localhost:2525`).
2. Zammad fetches the mail and creates a ticket; the customer is created automatically.
3. **The add-on** ([zammad_worker.py](scripts/zammad_worker.py)) takes every untriaged
   ticket, classifies it, extracts entities, routes it, applies tags and posts the draft
   as an internal note (FR-1…FR-6).
4. The operator edits the draft and sends a reply.
5. The message lands in the customer's mailbox (Mailpit `:8025`), `delivery_status: success`.
6. Feedback is collected: the draft is compared against the sent text →
   accepted / edited (with `edit_ratio`) / rejected (FR-7).
7. Everything is written to **the add-on's own store** — `data/live/*.jsonl` (the same
   contract as the synthetic `pilot/drafts.jsonl`), never into the customer's data.

## Manual flow: walk the loop yourself

The e2e scenario above runs everything automatically. To **be the operator yourself**
and watch the system record your actions, there is a separate set of tools: a clean
stand → a few real emails → your replies in the Zammad UI → a live board.

Menu items **R / I / W** in the launcher, or by hand:

```bash
python scripts/demo_reset.py --login admin@technova.test --password '<password>' --yes
```

Deletes **every** ticket in Zammad, empties both mailboxes and clears `data/live`. The
generated dataset (`reference`, `pilot`, `baseline`) is left alone. Without `--yes` it
is a dry run that only reports what it would remove.

```bash
python scripts/demo_inbox.py --login admin@technova.test --password '<password>'
```

Sends **four real emails** over SMTP `:2525`. The addresses and order numbers are taken
from `data/reference` — otherwise entity resolution has nothing to resolve against. The
scenarios are picked so that triage takes four different branches:

| Email | Branch | Purpose |
|---|---|---|
| `Where is my order ORD-…` | `draft` | send the draft **unchanged** |
| `Product return` | `draft` | **edit** the draft before sending |
| `Question about vacancies` | `refuse` | no KB article covers it (FR-6) |
| `This is ridiculous!!!` | `route_human` | emotionally charged, no draft is generated |

```bash
python scripts/zammad_worker.py --login admin@technova.test --password '…' --watch
```

Watch mode: both passes on a loop every 5 seconds. Both are idempotent, so repeated
runs never duplicate anything. Leave that window open and work in Zammad — the system
picks up your reply on its own.

**What to do in Zammad** (http://localhost:8080):

1. Open a ticket — at the bottom there is an internal note titled "AI draft — review
   before sending" (highlighted, invisible to the customer). Below the draft text is a
   meta line: category, confidence, route, model version.
2. Copy the draft text **up to the `---` separator**, click **reply** under the
   customer's message (that creates an Email article), paste and send. To record
   `accepted`, change nothing.
3. On the second ticket, paste and **edit** the text before sending — you get `edited`
   with an edit percentage and a diff.

**Where you see it** — the **Live flow** tab of the demo dashboard
(http://127.0.0.1:8765/#/live): counters for "sent unchanged / edited", and clicking a
row reveals the draft, the sent text and the difference between them. It refreshes
itself every 3 seconds.

**Mail flow**: inbound from customers at http://localhost:8026, outbound to customers at
http://localhost:8025. Both ends are visible: what arrived and what actually went out.

### The triage engine

[triage.py](scripts/triage.py) is a baseline **with no AI**: keyword scoring for
classification, regexes plus the product catalog for entities, the brief's rubric for
priority, KB coverage for citations, and thresholds for refusal. It is the bar the LLM
version has to clear:

```bash
python scripts/triage.py --eval --data data --limit 500
```

> ⚠️ **This baseline's numbers are inflated.** The keywords were written against the
> same templates the synthetic data is generated from (~4 phrasings per subcategory), so
> the match is nearly perfect. On real traffic with natural language, accuracy will be
> substantially lower. The baseline is useful as a working skeleton and as a floor for
> comparison, not as a quality forecast.

### Shadow mode: comparing engines on live traffic, without risking it

Offline evals need gold labels, which exist in synthetic data and never in production —
nobody is going to hand-annotate 2,200 tickets a month so you can compare two engines.
Just switching engines and watching CSAT means the customers find your regression before
you do. Shadow mode is the third option: **both engines run on live traffic, only one has
consequences.**

It is a third idempotent pass ([`pass_shadow`](scripts/zammad_worker.py:295)), not a
parallel call inside triage. That is deliberate: a shadow engine must never add latency to
the operator's path and must never be able to break it. It runs after the fact, on its own
schedule, reads the same customer text, and writes only to `data/live/shadow.jsonl` — it
makes no `set_routing`, `add_tag`, `post_note` or `send_reply` call at all, and a shadow
engine crash is recorded as a row with an `error` field rather than propagated.

```bash
python scripts/zammad_worker.py --login … --password … \
    --pass shadow --engine rules --shadow-engine llm
python scripts/eval_shadow.py
```

Launcher items **S** (shadow run) and **T** (the report). `--shadow-engine` defaults to the
opposite of `--engine`, and refuses to run if the two resolve to the same engine.

[eval_shadow.py](scripts/eval_shadow.py) reports agreement on category, subcategory, route,
priority and the draft/refuse decision; the actual disagreements; latency for both; and the
part that matters:

**The counterfactual.** For tickets where the operator has already replied, `sent_text` is
known — what a real person actually sent to a real customer. The same `edit_ratio` used for
the primary draft is computed for the shadow draft, which nobody ever saw. So the question
"whose drafts would have needed fewer edits" gets answered from live traffic, with no
annotation and no risk. The feedback loop built to improve a model turns out to also be the
mechanism for choosing between models: one signal, used twice.

**And here is the trap, which is worth more than the numbers.** On the first real run the
shadow engine scored a mean edit_ratio of 0.710 against the primary's 0.001 — apparently a
crushing loss. It is not a quality measurement at all. The operator had sent the *primary's*
draft verbatim, so `sent_text` **is** the primary's text; measuring the shadow against it
measures how differently the second engine phrases things, not how good it is. Send the
shadow's draft instead and the numbers invert.

The counterfactual is only honest when the primary engine alternates between tickets (so
each engine has tickets where its draft was the one sent — at which point you are running a
real A/B), or when operators write replies without leaning on either draft. This is not a
bug in the implementation; it is a property of shadow comparison that exists in every
production system that does it. The report prints an explicit warning below 10 tickets with
feedback, but it cannot detect this confound on its own.

### The RAG pipeline, and an ablation that argues against most of it

The retrieval above is one stage: embed the ticket, rank by cosine, cut at a threshold.
The full pipeline adds three optional stages around it, **all off by default**, each
selectable via `TP_RAG_STAGES` or `--stages`:

- **`rewrite`** — the LLM turns a rambling ticket (greeting, signature, order number,
  frustration) into a short retrieval query.
- **`hybrid`** — BM25 keyword scoring alongside the vector ranking, fused with Reciprocal
  Rank Fusion (RRF needs no score normalisation, which is why it is the default fusion
  choice), plus a category prior from the classifier.
- **`rerank`** — the LLM scores the top 5 candidates against the ticket. This is the stage
  that converts recall@3 into recall@1, which is what matters because generation grounds
  on `citations[0]` only.

```bash
TP_RAG_STAGES=hybrid python scripts/triage.py --eval --data data --limit 60
python scripts/eval_retrieval.py --ablate --limit 120
```

**The category prior is a soft boost, never a hard filter** ([category_boost](scripts/retriever.py:366)).
Filtering candidates to the predicted category is tempting and wrong: it chains two
independently-built components into a single failure path, so a misclassification would
make the correct article unreachable and retrieval could no longer recover from it. A
confidence-scaled boost lets a strong semantic match outrank a wrong prior.

**The threshold decision is made once, before any stage runs** ([Pipeline](scripts/retriever.py:442)).
`SCORE_THRESHOLD` was calibrated against raw cosine; RRF and rerank scores live on
entirely different scales. Rather than calibrate a new cutoff per configuration, the
"is anything relevant at all" question is answered from the raw cosine ranking, and the
stages only reorder what already passed. Reordering cannot make relevant what was far from
everything, so the two questions are genuinely separate — and the FR-6 refusal keeps
working identically in every configuration.

#### The ablation (112 gold-labelled tickets)

| config | recall@1 | recall@3 | MRR | stale@1 | nothing | +latency |
|---|---|---|---|---|---|---|
| off | 58.9% | 92.0% | 0.746 | 4.2% | 13.3% | — |
| hybrid | **97.3%** | 99.1% | **0.981** | 3.3% | 13.3% | ~0 |
| rewrite | 58.0% | 88.4% | 0.736 | 4.2% | **46.7%** | +4.0 s |
| rerank | 89–93% | 96.4% | 0.946 | **0.8%** | 13.3% | +3.9–5.1 s |
| hybrid,rerank | 91.1% | 100% | 0.952 | 3.3% | 13.3% | +4.2–5.5 s |

Read it carefully, because most of it is an argument for shipping less:

**`hybrid` looks like a free 38-point win, and the number is inflated.** Its category prior
comes from `triage.classify()` — the rules classifier, which scores 95% here *because its
keywords were written against the templates this data is generated from*. The same
contamination that inflates the rules baseline has leaked into retrieval through a new
channel. BM25 also benefits from the KB and the tickets sharing a template vocabulary. The
mechanism is sound; the number will not survive real traffic.

**`rewrite` did not merely fail to help — it broke a component it never touched.** The
"nothing above threshold" rate jumped from 13.3% to 46.7%: `bge-m3` cosine is sensitive to
query length, the threshold was calibrated on full tickets, and a short rewritten query
scores lower against 300-character articles. One in three tickets that used to get a draft
now gets a refusal. Pipeline stages are not isolated.

**Adding a stage can make things worse.** `hybrid` alone (97.3%) beats `hybrid,rerank`
(91.1%) — the reranker sometimes demotes a correct top-1. Stages do not stack.

**LLM stages carry ~3–4 points of measurement noise.** Two runs of `rerank` over the same
112 tickets gave 89.3% and 92.9%, at temperature 0. Any "+2 points" claim from a single
run is indistinguishable from nothing. Judging prompt changes needs repeated runs and an
interval, which this harness does not yet produce.

**Everything is off by default**, deliberately. A default tuned on synthetic data would
later read as a verified decision. Turn stages on explicitly, and re-derive the ablation
on your own traffic before trusting any row of that table.

### The anti-metric, measured on live data

Brief section 1.4 names the most dangerous failure mode in the system, and it is not a
wrong answer — it is a draft carrying a factual error that the operator did **not** catch
and sent anyway. Every other metric rewards that case: `accepted, 0% edits` is the best
score the feedback loop can produce, and it is exactly what this failure looks like from
the outside. The simulator has modelled it since day one (`_sim.audit_flag`); this
measures it on real operator behaviour.

```bash
python scripts/eval_antimetric.py
```

**What it can and cannot see.** "Factual error" is not decidable from data. What is
decidable is a subset: a draft that was accepted while grounded on an article the
knowledge base itself knows is stale. So this reports **stale-source acceptance — a lower
bound**, and says so in its own output rather than claiming to be the whole anti-metric. A
draft can be wrong while citing a perfectly current article; only a human or a judge model
finds that one. Naming the lower bound after the full metric would be precisely the
mistake this project keeps warning about.

Two counting rules carry the meaning, both covered by tests:

- **A refusal is never flagged.** Even if retrieval touched a stale article, the operator
  saw no text and could not be misled. Counting those would inflate the metric with
  consequence-free events.
- **Edits over 20% count as "the operator caught it"** and are reported in their own
  column. Same stale source, but a human rewrote the answer — that is the system
  *working*, and the metric must not punish the case where the last line of defence held.

Reading the hidden `_sim.outdated` field is legitimate here and nowhere else: an audit
tool is allowed to know ground truth, which is what makes it an audit. Production code
never looks, which is exactly why real retrieval surfaces stale articles at all.

**On the first live run it found one**, on a ticket whose draft had been sent verbatim —
grounded on KB-003, which contradicts the current KB-002 while both sit at
`status: "active"`. Formally that is 50% of accepted drafts, which is nonsense on a sample
of two, and the script says so loudly. The percentage is not the output. **The list of
rows to audit is the output** — the point is not to replace the brief's manual audit of
~100 tickets a month, but to make it cheap: the auditor reads the handful of tickets where
the prior probability of a problem is high, instead of a random hundred.

### Engine alternation: making the counterfactual honest

The confound above has a fix: alternate which engine is primary. Then each engine has
tickets where **its** draft was the one the operator actually saw and edited, and "mean
edit_ratio of the draft that was shown, grouped by engine" becomes a measurement instead
of an artifact.

```bash
python scripts/zammad_worker.py --login … --password … --pass all --engine ab
python scripts/eval_shadow.py
```

Launcher item **A**. `--ab-engines` names the pool (default `rules,llm`).

Assignment is `zammad_id % len(engines)` ([`assign_arm`](scripts/zammad_worker.py:98)) —
**deterministic on purpose**. `pass_triage` is idempotent and gets re-run constantly, by
every manual pass and every `--watch` poll. A random or counter-based choice would be free
to hand the same ticket a different primary on a later run, quietly mixing two engines'
drafts under one ticket and corrupting the very comparison the A/B exists to make.

Under `ab`, `--shadow-engine` defaults to `complement`: the shadow is whichever pool engine
was *not* primary for that ticket. Every ticket ends up with both drafts, while the one
actually sent alternates.

`eval_shadow.py` gains an A/B section reporting, per arm: n, mean and median edit_ratio,
accepted and accepted-by-rule rates, arm balance, and — the column that stops the table
from lying — **refusal rate**. An engine that declines to draft more often looks better on
edit_ratio purely by drafting less, on the easy tickets only. Without that column you can
read the result exactly backwards.

The old counterfactual section is kept, relabelled as the secondary confounded view. Under
`ab` its confound shrinks but does not vanish: a shadow draft was still never shown to
anyone.

### Retrieval: a real one, and how to know it is real

Retrieval used to be a lie. `retrieve_kb()` looked up a hand-written
`{subcategory: [kb_id]}` table, keyed off the very label the generator had assigned. It
could not miss, could not rank a wrong article first, and could not surface a stale one —
so three whole classes of production failure were invisible.

It is now embedding-based ([retriever.py](scripts/retriever.py)): the ticket text is
embedded with `bge-m3` through Ollama and ranked against the 23 KB articles by cosine
similarity, with a score threshold below which **nothing** is returned. That last part is
what turns the FR-6 `no_kb_article` refusal from decoration into a real signal.

```bash
python scripts/kb_index.py --build          # embed the KB, writes data/reference/kb_index.json
python scripts/kb_index.py --check          # is the index still in sync with the KB?
python scripts/eval_retrieval.py --limit 300
TP_RETRIEVER=oracle python scripts/triage.py --eval --data data --limit 60   # the old behaviour
```

Two backends behind one interface: `LocalIndex` (pure-Python cosine over a JSON index, the
default, zero dependencies) and `QdrantIndex` (Qdrant over REST, `--backend qdrant`). They
return identical rankings; the vector store is an implementation detail, which is the point
of putting it behind an interface. If the index or Ollama is unreachable, retrieval falls
back to the oracle rather than taking the pipeline down.

**Retrieval is evaluated on its own** ([eval_retrieval.py](scripts/eval_retrieval.py)) —
2857 gold rows carry `kb_article_ids`, so ranking quality can be scored without touching
classification. This separation is the whole lesson: in a RAG system the failure is
usually in retrieval, but it *presents* as the model hallucinating, and a team that only
measures answer quality will spend months tuning prompts against a retrieval bug.

| | real (bge-m3) | oracle |
|---|---|---|
| recall@1 | 63.6% | 100% |
| recall@3 | 91.4% | 100% |
| recall@5 | 96.9% | 100% |
| MRR | 0.777 | 1.000 |

Only one triage metric moves: the draft/refuse decision, 100% → 91.7%. Classification,
entities, priority and routing are untouched, because retrieval sits downstream of them.
The 100% was never quality — it was the oracle never letting the refusal branch fire.

**The finding that matters.** Stale articles (KB-003 / KB-009 / KB-012 — outdated, contradicting
the current ones, all still `status: "active"`) now surface in **4.2% of top-1 results and
30.5% of top-3**. The oracle reported 0%, not because it was good but because those
articles were never in its table. Risk 1.8 from the brief — "the knowledge base is stale
and contradictory" — has been in the data since day one and only now has a number
attached: roughly one draft in twenty is grounded on a document that contradicts current
policy, and it will cite it confidently, in the correct format.

Note that `triage_llm.py` grounds on `citations[0]` only, so the number that governs draft
quality is recall@**1** = 63.6%, not the prettier recall@3. Reporting @3 or @5 because the
figure looks better, while generation uses top-1, is a standard way to mislead yourself
with RAG metrics.

The threshold (0.55) was derived from a score distribution, not guessed: correct top-1 hits
have a median cosine of 0.663, true "nothing fits" cases 0.514, and wrong hits sit between
them at 0.610. The distributions overlap, so no clean cut exists — 0.55 catches 67% of the
genuine no-match cases at the cost of 4% of good answers, deliberately biased that way
because the cost matrix (1.5) prices a false refusal as cheap.

### The LLM engine (local, no cloud)

[triage_llm.py](scripts/triage_llm.py) implements the exact same contract on top of a
local model served by Ollama. Stdlib HTTP only, no SDK, nothing leaves the machine.

```bash
docker compose -f sandbox/docker-compose.ollama.yml up -d
docker exec -it ticketpilot-ollama ollama pull qwen3:14b

python scripts/triage_llm.py --text "Where is my order ORD-557214?"
python scripts/triage_llm.py --eval --data data --limit 60
python scripts/zammad_worker.py --login … --password … --engine llm --pass triage
```

Already running an Ollama? Point at it instead: `TP_OLLAMA_HOST`, `TP_LLM_MODEL`,
`TP_LLM_TIMEOUT`. On a smaller machine use `qwen3:8b` or `llama3.2:3b`.

**Who decides what.** This is the part worth copying into a real project:

| Step | Owner | Why |
|---|---|---|
| FR-1 classification | model | reading intent from free text is what a model is for |
| FR-5 draft wording | model | phrasing is the other thing it is for |
| FR-2 entities | code | an order number is a regex plus a lookup; a model would invent plausible ones |
| FR-3 priority | code | it is policy from the brief's rubric, not a prediction |
| FR-4 routing | code | a lookup table over the category |
| FR-6 refusal | code | you must be able to say *why* it refused, and change the rule without re-prompting |

**Grounding.** The model never chooses its own sources. Retrieval hands it one KB article
and it may use only the facts in that article; the `Sources:` line is appended by code, so
a citation cannot be invented. The model writes the body of the letter, nothing else.

**Guardrails on the output** ([check_guardrails](scripts/triage_llm.py:176)) — because a
grounded prompt is a request, not a guarantee:

- an invented promise (discount, voucher, credit, compensation, waived fee) kills the
  draft entirely → `guardrail_promise`. In the cost matrix (1.5) this is the *critical*
  row: it creates a legal obligation.
- a time window that appears in neither the article nor the reference facts →
  `guardrail_unsupported_number`.
- an empty or stub generation → `generation_failed`.

Tested offline in [tests/test_llm_guardrails.py](tests/test_llm_guardrails.py); no model
needs to be running for those tests to protect you.

**Degradation** (brief 1.6). Any transport error, timeout or malformed answer falls back
to the rules engine, and `model_version` records that it happened. Support keeps working
when the model is down.

**Measured on the same 60 tickets** (RTX 5060 Ti, qwen3:14b, warm):

| | rules | qwen3:14b |
|---|---|---|
| Category (FR-1) | 95.0% | 95.0% |
| Subcategory | **95.0%** | 93.3% |
| Routing (FR-4) | 95.0% | 95.0% |
| draft/refuse decision | 100% | 100% |
| Latency per ticket | ~1 ms | ~1–3.5 s |

The rules engine wins, and that is not a surprise — see the warning above: its keywords
were written against the very templates this data is generated from. The honest reading
is that **this benchmark cannot tell you which engine is better**, only that the LLM path
works end to end and costs three orders of magnitude more latency. Deciding between them
needs real traffic, where the keyword advantage disappears.

That is exactly why the baseline exists. Without it, 93.3% would have looked like a
success.

The port to the helpdesk is isolated in the `Helpdesk` class
([zammad_worker.py](scripts/zammad_worker.py)): `open_tickets`, `articles`,
`tags/add_tag`, `set_routing`, `post_note`, `send_reply`. Swapping Zammad for another
system means rewriting that class — the pipeline and the metrics stay untouched.

## What gets generated

| File | Contents | Purpose |
|---|---|---|
| `reference/customers.jsonl` | 6,000 customers: language, city, segment (VIP ≈ 6%), contacts | CRM context, PII for masking tests |
| `reference/orders.jsonl` | ~10,000 orders: product, amount, carrier, purchase channel | entity resolution, customer history |
| `reference/products.jsonl` | catalog of 25 products (invented brands) | product names inside ticket texts |
| `reference/operators.jsonl` | 12 L1 operators, groups, pilot arm (exp/ctrl/none) | A/B analysis |
| `reference/kb_articles.jsonl` | 23 knowledge-base articles (see below) | sources for drafts (FR-5), RAG eval |
| `baseline/tickets.jsonl` | 4,400 tickets over 2 months "before rollout" | model input |
| `baseline/gold_labels.jsonl` | gold annotation for every ticket | eval for FR-1..FR-4, FR-6 |
| `baseline/ops_log.jsonl` | operational log: AHT, FRT, misrouting, CSAT | the baseline table from section 1.1 |
| `pilot/tickets.jsonl` + `gold_labels.jsonl` | 3,080 tickets over the 6-week pilot | same, for the pilot window |
| `pilot/drafts.jsonl` | the simulated system's output: classification, entities, route, draft/refusal, latency, tokens, cost | the metrics dashboard demo (FR-8) |
| `pilot/operator_actions.jsonl` | operator actions: accepted / edited (with diff) / rejected | the feedback dataset (FR-7) |
| `pilot/ops_log.jsonl` | pilot operational log split by exp/ctrl/none arm | checking the acceptance criteria (1.7) |
| `manifest.json` | seed, full config, sha256 and row count for every file | reproducibility |

## Record schemas (key fields)

**Ticket** — only what the system can see at input:
```json
{"ticket_id": "TCK-20260615-00001", "created_at": "...", "channel": "email|chat|web_form",
 "language": "en", "customer_id": "C-01115", "subject": "…|null", "body": "…",
 "prior_ticket_ids": ["TCK-…"]}
```

**Gold annotation** (a separate file, so tickets can be fed to a model blind):
```json
{"category": "delivery", "subcategory": "where_is_order",
 "secondary_category": null, "ambiguous": false, "emotional": false, "vip": false,
 "signals": ["churn_threat", "legal_threat", "repeat_contact", "vip"],
 "priority": "P1|P2|P3", "route_group": "L1-Logistics",
 "kb_article_ids": ["KB-010"], "expected_action": "draft|refuse|route_human",
 "refuse_reason": "no_kb_article|ambiguous_request|missing_data_access|…|null",
 "entities": [{"type": "order_id", "text": "ORD-83940", "field": "body|subject",
               "start": 27, "end": 36, "norm": "ORD-839400|null",
               "corrupted": true, "actual": "ORD-839400"}]}
```
Entity spans are character offsets and always line up with the text (guaranteed by a
test). Types: `order_id`, `product` (norm = SKU), `amount`, `incident_date` (norm =
ISO), `purchase_channel` (norm = site/app/…), `email`, `phone`, `customer_ref`.

**Draft** (`drafts.jsonl`): `action` = draft / refuse / route_human; `predicted.*` is the
classification and route with confidences; `citations` are KB references (FR-5);
`latency_ms`, `tokens_*`, `cost_usd` feed the financial part of the dashboard.
The **`_sim`** field holds the simulation's hidden truth (whether there was a factual
error, whether it should have refused): no such field exists in a real system — use it
only for eval and audit.

**Operator action** (`operator_actions.jsonl`): `action` = accepted / edited / rejected,
`edit_ratio` (share of changed characters), `accepted_by_rule` (accepted, or edits under
20% — the metric definition from section 1.4), `diff` (unified diff), `reject_reason`,
and `_sim.audit_flag` — the **anti-metric**: a draft carrying a factual error that the
operator failed to notice and accepted. A manual sample audit should surface exactly
these rows.

## The generation model — what is deliberate

- **Repeat-contact chains** (~8%): the same customer, the same problem; later tickets
  reference the earlier ones (`prior_ticket_ids`) and get angrier.
- **Two-topic messages** (~7%): "and one more question…" → `ambiguous: true`, with the
  gold action being a refusal for `ambiguous_request` (FR-6).
- **Emotionally charged** (~6.7%): caps and exclamation marks → `route_human` with no
  draft (out of scope per the brief).
- **Priority signals**: threats to switch to a competitor, mentions of the consumer
  protection agency or court, repeat contact, VIP — with correlated probabilities
  (delivery delays make people angry more often).
- **Realistic noise**: typos (more of them in chat), missing order numbers (~22% where
  one would be relevant), **corrupted numbers** (~6%: a dropped or transposed digit —
  `corrupted: true`, the true value in `actual`), vague dates ("last week"), overnight
  tickets, weekly seasonality.
- **Language**: all tickets in English; style varies by channel (email is more formal,
  chat is short, lowercase and typo-prone).
- **Operator trust curve**: the base acceptance probability rises from 0.45 (week 1) to
  0.63 (week 6) — the adaptation is visible on the dashboard.
- **Draft errors** (~3.5%): a wrong fact, a citation of a stale article, or an invented
  compensation promise (a guardrail violation from the cost-of-errors matrix). Operators
  catch ~80%; the rest become anti-metric cases.
- **The pilot covers 4 groups out of 5**: in L1-General one operator sits outside the
  experiment, so the `other` category (where most refusals are `no_kb_article` /
  `missing_data_access`) deliberately never reaches the exp arm — as in a real, cautious
  pilot.

## Annotation rubrics (deterministic rules)

**Priority**: P1 — a legal threat, or (churn + VIP), or (repeat + churn); P2 — any
single signal, or a "hot" subcategory (damaged package, double charge, "delivered but
not received", warranty claim); P3 — everything else.

**Expected action**: emotional → `route_human`; `partnership` / `vacancy` → refuse
(`no_kb_article`); `loyalty_balance` → refuse (`missing_data_access` — the loyalty
system is not part of the integration); `unclear` and two-topic → refuse
(`ambiguous_request`); otherwise → draft. The asymmetry from section 1.5 is respected: a
false refusal is cheap, so the rules are conservative.

## Knowledge base

The public dialogue datasets (Kaggle Twitter Support, MultiWOZ, Ubuntu Corpus) **have no
knowledge base**, so the KB here was constructed by hand for this domain — 23 English
articles: return and exchange procedures, refund timelines, delivery, warranty,
subscriptions, common technical failures. The numbers are consistent across articles,
drafts and ticket texts (14 days to return, 5–7 business days for a refund, SwiftPost
1–3 days, and so on).

**A deliberate trap** (risk 1.8, "the knowledge base is stale and contradictory"):
articles `KB-003`, `KB-009` and `KB-012` are outdated and contradict the current
`KB-002`, `KB-008` and `KB-011`, yet they carry `status: "active"`. The truth lives only
in the hidden `_sim.outdated` field. The simulated system sometimes cites exactly those
(error type `outdated_cite`). This is a ready-made test case for the "audit the
knowledge base before building anything" stage.

## Configuration

Every knob lives in `datagen/config.py` (`GenConfig`): volumes, phase windows, language
/ channel / category shares, noise levels, the simulated system's quality
(classification accuracy, entity recall, draft error rate), and the economics (token
prices, cost of a person-hour). Override with a JSON file:

```bash
python -m datagen generate --out data_big --config configs/stress.json
```

`configs/stress.json` (included as an example) doubles the volume and worsens baseline
quality. Frequently used parameters are exposed as flags: `--seed`,
`--tickets-per-month`, `--customers`, `--baseline-months`, `--pilot-weeks`.

## How to use it for evals

| Requirement | Dataset | Metric |
|---|---|---|
| FR-1 classification | `tickets` → compare with `gold.category/subcategory` | accuracy/F1, reported separately for `ambiguous` |
| FR-2 entities | `gold.entities` with spans | span F1; low confidence is expected on `corrupted` |
| FR-3 priority | `gold.priority`, `gold.signals` | recall on P1 (a missed urgency is an expensive error) |
| FR-4 routing | `gold.route_group` vs your route | accuracy ≥ 94% |
| FR-5 drafts | `drafts.text` + `citations` against the KB | citations present, fact-check against `FACTS` |
| FR-6 refusals | `gold.expected_action == "refuse"` | refusal precision/recall by reason |
| FR-7 feedback | `operator_actions` | share of `accepted_by_rule` ≥ 55% |
| Anti-metric | `operator_actions._sim.audit_flag` | simulates the monthly 100-ticket audit |
| PII masking | `entities` of type email/phone plus email signatures | masking recall |

## Limitations (deliberate)

- Chat is a single message, not a thread; real chat conversations are multi-turn.
- CSAT is generated by a simple linear model of delays and misrouting — fine for
  dashboards, not for causal analysis.
- Language variety is bounded by the template banks (~4 variants per subcategory); too
  little to train a generative model on, enough to evaluate a pipeline.
- `_sim.*` is god's-eye truth that does not exist in production; never feed it to a model.

## Code layout

```
datagen/
  config.py    — all generation parameters (GenConfig)
  catalog.py   — category taxonomy, products, groups, KB coverage
  textbank.py  — text templates (en): bodies, subjects, signal phrases, drafts
  entities.py  — template rendering with span tracking and noise
  customers.py — customers, orders, operators
  kb.py        — 23 knowledge-base articles (3 deliberately stale)
  tickets.py   — plan → text → gold labels (chains, noise, signals)
  pilot.py     — simulation of the system (FR-1..6) and operator actions (FR-7)
  ops.py       — baseline/pilot operational logs (AHT, FRT, CSAT, misrouting)
  report.py    — validation report against the brief's targets
  server.py    — demo server: static files + JSON API (stdlib)
  pipeline.py  — orchestration; writers.py — JSONL + manifest
frontend/      — demo SPA: dashboard, live flow, queue, ticket, KB (vanilla JS, no build)
sandbox/       — Mailpit override for the upstream Zammad stack, plus a local Ollama
scripts/
  triage.py      — rules engine (FR-1..FR-6), the baseline to beat
  triage_llm.py  — same contract on a local LLM; model reads and writes, code decides
  retriever.py / kb_index.py — embedding retrieval, plus the optional RAG pipeline
                     (rewrite / hybrid / rerank), all off unless TP_RAG_STAGES says so
  eval_retrieval.py — scores retrieval on its own: recall@k, MRR, stale-article rate
  eval_shadow.py — primary vs shadow engine: agreement and the operator counterfactual
  eval_antimetric.py — accepted drafts grounded on stale sources (brief 1.4)
  zammad_worker.py — the add-on: triage, operator-feedback and shadow passes
  demo_reset.py / demo_inbox.py — clean stand and four seeded customer emails
  e2e_demo.py    — the whole chain in one run; start.ps1 — launcher menu
tests/         — determinism, span integrity, rubrics, distributions
```
