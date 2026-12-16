# Workflow and architecture

Two questions decide every stage: does this need judgement, and does it need to be reversible?

Judgement goes to the model: reading a messy message and pulling out need, budget, timeline
and who decides. Everything with a side effect stays in code: status transitions, de-duplication,
routing, message caps, opt-outs, the claim check on outgoing text, retries. A prompt change can
move a score. It cannot by itself send something to a stranger.

## Sources → stages → outputs

```mermaid
flowchart LR
    subgraph Sources
      A1[Instagram DM<br/>mid] 
      A2[Instagram comment<br/>comment id]
      A3[Instagram lead form<br/>leadgen id]
      B1[Website form<br/>event_id]
    end

    A1 --> N[Normalise<br/>one lead schema]
    A2 --> N
    A3 --> N
    B1 --> N

    N --> G[Screen<br/>injection / sensitive / opt-out]
    G -->|opt-out| O1[(status: opted_out<br/>no contact ever)]
    G -->|injection| O2[(handover: high<br/>message discarded)]
    G -->|clean| D[Dedupe]
    D -->|existing identity| M[(merge + activity<br/>no second message)]
    D -->|new| Q[Qualify<br/>structured extraction]
    Q --> S[(CRM write<br/>lead + qualification)]
    S --> SC[Score<br/>Hot / Warm / Cold + confidence]
    SC --> GD[Guards<br/>demote only]
    GD --> R{Route}
    R -->|sensitive, thin, no contact| H[(handover queue)]
    R -->|Hot ≥ 0.70| K1[Booking invite]
    R -->|Warm| K2[Clarify or follow up]
    R -->|Cold| K3[Nurture or park]
    K1 --> DL[Deliver<br/>dedupe key, cap 3]
    K2 --> DL
    K3 --> DL
    DL -->|fail after retries| H
```

## Stage detail

| Stage | Model or code | Input | Output | On failure |
| --- | --- | --- | --- | --- |
| Capture | code | raw webhook body | `NormalizedLead` with `source_event_id` | `PayloadError` → `error_queue`, HTTP 422, nothing stored |
| Screen | code | message text | injection hits, sensitive flags, opt-out | n/a (cannot fail) |
| Dedupe | code | identity keys | existing `lead_id` or a new one | n/a |
| Qualify | model + schema validation | lead text + known fields | `Qualification` | repair ×3, then reference-model fallback, lead marked `degraded`, error queued |
| Store | code | qualification | `leads` row, `activities`, `audit_log` | `error_queue`; the stage is retried by the caller |
| Score | model + schema + guards | qualification + text | `Scoring` with signals, reason, confidence | same fallback path as qualify |
| Route | code | score, confidence, flags, message count | `RouteDecision` + target status | illegal transition → `error_queue`, status forced with an audit entry |
| Act | code + templates | route decision | `messages` row, or `handovers` row | delivery retries ×3 → `error_queue` → handover |
| Deliver | code | rendered body | simulated row, or SMTP send | retry, then handover with the failure reason |

## Data model

```
leads           one row per person: status, contact, extracted fields, score, confidence,
                owner, message count, opted_out
identities      one row per dedupe key (email / phone / handle / name+company) -> lead_id
activities      append-only history: captured, qualified, scored, message_sent,
                duplicate_merged, handover_created, opted_out
messages        every outbound message with a unique dedupe_key
handovers       the human queue: reason, priority, suggested next step, status
audit_log       per stage: input (masked), model, prompt version, output, decision, action,
                latency, tokens
error_queue     stage, error class, masked payload, attempts, next retry
processed_events  source_event_id -> lead_id, for webhook idempotency
```

## Status flow

```
new → qualifying → scored → booking_sent ─┐
                  ↘ needs_info ───────────┤
                  ↘ handed_over ──────────┼→ closed
                  ↘ nurture ──────────────┤
                  ↘ followup_sent ────────┘
any (except closed/opted_out) → opted_out  (terminal, no further contact)
```

Every arrow above exists in `status.py` as an allowed transition, and nothing else does. An
illegal move raises `InvalidTransition`; the pipeline records it in the error queue rather than
silently forcing a state.

## Idempotency and de-duplication, concretely

* **Repeated webhook.** `processed_events` is keyed on the channel's own id (`mid`, `leadgen_id`,
  comment id, `event_id`). A replay returns the existing lead with `idempotent_replay: true`,
  and no stage runs again.
* **Same person, two channels.** `identities` is checked on email, last ten phone digits,
  Instagram handle and an exact name+company key. A hit merges: identities are added, the
  source is noted, an activity is written, a missing contact field is filled, and no message is
  sent. Measured in the harness: two pairs, one lead each, one message each.
* **Repeated message.** `messages.dedupe_key` is unique (`lead_id:template_id`), so even a
  retried delivery cannot send the same template twice.

## What a person sees

`python -m leadflow.cli review` prints the queue with priority, score, confidence, the reason
the lead was escalated and the suggested next step. `show` prints the lead's full history;
`audit` prints the per-stage trail with masked input, model, prompt version and decision.
`GET /review/queue` and `GET /leads/<id>` expose the same data over HTTP.
