# Agentic lead automation for a services business

Capture → Qualify → Store → Score → Act, with a clear point where a human takes over.

Enquiries arrive from Instagram (DMs, comments, lead forms) and from a website form.
The workflow normalises them into one record, extracts the facts with a schema-validated
model call, de-duplicates the person across channels, scores Hot / Warm / Cold against a
written rubric, and then either starts a booking conversation, sends a follow-up, parks the
lead for nurture, or hands it to a person with the reason attached.

Everything runs with no accounts, no API keys and no network:

```bash
make install
make test          # 35 tests
make demo          # one hot, one warm, one cold and one adversarial lead end to end
make eval          # the full harness over 37 labelled leads, both prompt packs
```

Python 3.10+, the only dependency is `pydantic`.

## What it does, stage by stage

| Stage | What happens | Where |
| --- | --- | --- |
| 1. Capture | Instagram DM / comment / lead-form and website-form payloads are normalised to one `NormalizedLead`. Each event carries a stable `source_event_id`. | `src/leadflow/normalize.py` |
| 2. Screen | Injection patterns, sensitive cases and opt-outs are detected **before** any model call. An injecting message is discarded as evidence. | `guardrails.py` |
| 3. Qualify | One structured model call returns a `Qualification`: need, budget amount and band, timeline, decision maker, company, location, missing fields, up to two clarifying questions, per-field confidence. Validated against a Pydantic schema, repaired on failure. | `agents/qualifier.py`, `llm/structured.py` |
| 4. Store | SQLite CRM: `leads`, `identities`, `activities`, `messages`, `handovers`, `audit_log`, `error_queue`, `processed_events`. Every stage writes, so a crash leaves a trail. | `store.py` |
| 5. Score | One structured model call returns Hot / Warm / Cold, a reason, a confidence and the signals used. Then deterministic guards, declared in the prompt pack, can only lower the score. | `agents/scorer.py` |
| 6. Route | Code, not a prompt: sensitive → human; no contact → human; injection → human; low confidence → human; Hot and confident → booking invite; Warm → follow-up or clarifying questions; Cold → nurture. | `agents/router.py` |
| 7. Act | Messages are approved templates, filled only with facts we hold, and pass a claim check before sending. Delivery is simulated by default, SMTP is wired. Failures retry, then queue and hand over. | `agents/followup.py`, `delivery.py` |

```mermaid
flowchart TD
    A[Instagram DM / comment / lead form] --> C
    B[Website form] --> C
    C[Capture: normalise to one lead schema] --> D{Guardrails<br/>injection / sensitive / opt-out}
    D -->|opt-out| Z1[Status opted_out<br/>no contact]
    D -->|injection| H1[Human review<br/>message discarded]
    D -->|clean| E{Dedupe on<br/>email / phone / handle / name+company}
    E -->|known person| M[Merge into existing lead<br/>no second message]
    E -->|new| F[Qualify: structured extraction<br/>schema validated, repaired, retried]
    F --> G[Store: SQLite CRM<br/>+ activity history + audit log]
    G --> I[Score: Hot / Warm / Cold<br/>reason + confidence + signals]
    I --> J[Guards: rubric rules in code<br/>can only lower the score]
    J --> K{Route}
    K -->|sensitive / thin evidence / no contact| H2[Human handover queue<br/>reason + suggested next step]
    K -->|Hot, confident| L1[Booking invite<br/>consultation link]
    K -->|Warm| L2[Clarifying questions<br/>or personalised follow-up]
    K -->|Cold| L3[Nurture or park]
    L1 --> N[Delivery: simulated or SMTP<br/>retries, dedupe key, message cap]
    L2 --> N
    L3 --> N
    N -->|delivery failed| H2
```

Failure paths are first class, not an afterthought: a model timeout falls back to a
deterministic extractor, marks the lead degraded and hands it to a person rather than
sending an automated message from a fallback read; malformed JSON is repaired up to three
times; a CRM write failure or delivery failure lands in `error_queue` and the lead goes to a
human; a repeated webhook replays instead of duplicating; a person who already received a
message never gets the same one twice.

## Running it

```bash
# a single payload
PYTHONPATH=src python -m leadflow.cli ingest --source website --file data/sample_payloads/website_warm.json

# the demo set
PYTHONPATH=src python -m leadflow.cli demo

# what a human has to look at
PYTHONPATH=src python -m leadflow.cli review

# one lead's history, and its audit trail
PYTHONPATH=src python -m leadflow.cli show --lead-id <id>
PYTHONPATH=src python -m leadflow.cli audit --lead-id <id>

# the webhook server
PYTHONPATH=src python -m leadflow.api     # POST /webhooks/instagram, /webhooks/website
```

Webhook calls must carry `X-Leadflow-Signature: sha256=<hmac of the raw body with
LEADFLOW_WEBHOOK_SECRET>`. A retried webhook returns `idempotent_replay: true` and does
nothing else.

### Using a real model

The pipeline talks to a `Provider`. Two are included:

* `reference` (default): a deterministic, rule-based model that consumes the same prompts
  and rubric as a hosted model. It exists so the harness runs with no key and so tests are
  deterministic. It is the baseline in the evaluation, not a substitute for a frontier model.
* `openai`: any OpenAI-compatible `/chat/completions` endpoint (OpenAI, Groq, Together, a
  local vLLM or Ollama gateway). Set `LEADFLOW_PROVIDER=openai`, `LEADFLOW_BASE_URL`,
  `LEADFLOW_MODEL` and `OPENAI_API_KEY`. No pipeline code changes.

```bash
LEADFLOW_PROVIDER=openai LEADFLOW_MODEL=gpt-4o-mini OPENAI_API_KEY=... make eval
```

## Assumptions I made, and why

The brief left these open; each one is a decision I would defend in the walkthrough.

1. **SQLite as the CRM.** The brief prefers Supabase. A reviewer should be able to clone and
   run this without provisioning anything, so the store is SQLite behind a small `Store`
   class with no SQLite-only types or triggers: moving to Postgres/Supabase is a connection
   string and a schema port, not a rewrite.
2. **Simulated delivery.** The brief allows it. Messages are rendered, claim-checked, written
   to the `messages` table with a dedupe key, and logged. SMTP is implemented and switches on
   with `LEADFLOW_DELIVERY=smtp`. WhatsApp would be a second transport behind the same
   `Delivery` interface.
3. **A message cap of 3 per lead, and no message after an opt-out.** Both are enforced in
   code, not in a prompt, and both are tested.
4. **Booking means an invite with a scheduling link, not a booked slot.** Holding a calendar
   slot on someone's behalf is a commitment; the workflow sends a link and lets the lead
   choose.
5. **Confidence is about evidence, not enthusiasm.** A two-line message is low confidence even
   when it sounds promising. Below 0.50 a Warm or Hot lead goes to a human; a low-confidence
   Cold is parked instead, because being wrong there costs a missed nurture rather than a
   message to a stranger.
6. **A repeated enquiry merges and does not re-run the workflow.** Re-scoring on a duplicate
   would risk a second automated message. A human can re-run it deliberately.
7. **An injecting message is discarded as evidence.** The lead is scored on channel facts
   (name, company, contact) and sent to a person. Anything else lets a stray "immediately"
   inside the attack raise the timeline.
8. **Dedupe prefers a missed merge to a false one.** Email, phone, handle and an exact
   name+company key; fuzzy matching is deliberately absent, because a false merge destroys a
   lead's history and a missed merge is visible and fixable.

## Honest limitations

* **The evaluation ran on the reference model, not on a hosted LLM.** No API key was available
  in the environment this was built in, so every number in `eval/report.md` is the
  deterministic baseline plus the prompt-pack comparison. The OpenAI path is implemented and
  unit-tested against recorded responses, but its accuracy is not measured here. That is the
  first thing I would run with a key.
* **The reference model reads English only.** Hinglish budget and need survive; a Spanish
  enquiry and a badly misspelt message do not. Both are in the dataset as measured misses.
* **Multi-need messages collapse to one tag.** "A website and SEO" is labelled with whichever
  tag matches first. A real model would return a list; the schema keeps one field for
  simplicity and the eval measures that field.
* **No observability backend.** The audit log records input (masked), model, prompt version,
  output, decision and action per stage, which is enough to reconstruct a decision, but there
  are no traces in Langfuse or LangSmith.
* **No dashboard.** The review queue is a CLI command and a JSON endpoint.

## How this was built

I built this with an AI coding agent working under my direction: it drafted the code, the
prompts, the harness and the first pass of these documents, and I set the design decisions,
reviewed the output and ran the tests and the evaluation. The brief allows AI assistants and
asks for disclosure; this is it. The design choices above, the rubric weights and the failure
analysis are mine to defend, which is what the walkthrough is for.

## Repository map

```
src/leadflow/
  normalize.py      channel adapters (Instagram DM / comment / lead form, website form)
  dedupe.py         identity keys and merge
  guardrails.py     injection screening, sensitive detection, opt-out, PII masking
  models.py         Pydantic schemas: lead, qualification, scoring, routing, result
  status.py         the lead status machine, enforced in code
  store.py          SQLite CRM, activity history, audit log, error queue, idempotency
  pipeline.py       the five stages, in order, with the failure paths
  delivery.py       simulated and SMTP delivery with retries
  llm/              provider interface, OpenAI-compatible client, reference model,
                    schema-validated structured output with repair
  agents/           qualifier, scorer, router, follow-up templates, handover
  prompts/v1, v2/   the versioned prompt packs (qualify + score, rubric embedded)
  prompts/schema/   JSON Schemas for the two model outputs
  api/              webhook receiver with HMAC verification
data/synthetic/     37 labelled leads with the reason for each label
data/sample_payloads/  the four demo payloads
eval/run_eval.py    the harness; writes eval/results.json and eval/report.md
docs/               workflow, scoring rubric, prompt design notes, evaluation report,
                    PRD, reflection
```
