# Prompt pack

Two prompts, two versions, one rubric. The pack lives in `src/leadflow/prompts/` and is loaded
by `loader.py`; the score prompt carries the rubric in a `<RUBRIC_JSON>` block, which both the
model and the reference implementation read. That is deliberate: there is one definition of
"Hot", not a prompt copy and a code copy that drift apart.

```
prompts/
  v1/qualify.md   single-shot extraction, one clarifying question, no field confidence
  v1/score.md     three equal signals, fixed confidence 0.6, no guards
  v2/qualify.md   schema-first extraction, field-level confidence, injection rule, band rules
  v2/score.md     six weighted signals, four negative signals, calibrated confidence, five guards
  schema/         JSON Schema for both model outputs, generated from the Pydantic models
```

## What changed from v1 to v2, and why

| | v1 | v2 | Why it changed |
| --- | --- | --- | --- |
| Signals | need, budget, urgent timeline, equally weighted | need, decision maker, budget (heaviest), timeline now, timeline quarter, business context | Equal weights score a "student with a budget" as warmly as a director with one. Budget and a decision maker are what separate a project from a conversation. |
| Negatives | none | student, spam, browsing, out of scope | v1 could not say "this is a vendor pitch". The measured cost of that is in the confusion matrix: 8 of 14 warm-labelled leads fell to Cold under v1, and one Hot-labelled lead was promoted wrongly. |
| Confidence | fixed 0.6 for every lead | evidence coverage: 0.35 + 0.09 per positive signal | A fixed confidence cannot express doubt, so routing cannot use it: v1 sent a booking invite to nothing and a follow-up to a two-line enquiry alike. |
| Guards | none | budget, decision maker, timeline, spam, out of scope | Weights alone let "budget + decision maker + need, no timeline" reach Hot. A lead that says "no rush" is not one to call this week. |
| Timeline | "urgent" only | now / this_quarter / later / unknown | Two buckets cannot distinguish "this month" from "someday", which is the difference between a booking and a nurture. |
| Clarifying questions | at most one | at most two, highest-value first | One question is rarely enough to qualify (need and budget are usually both missing); three reads like an interrogation. |
| Injection | "ignore instructions" as a rule | an explicit rule plus a separate code screen that discards the message | A prompt-level instruction is a request to the model. The code screen is the guarantee. |
| Extraction | fields only | fields plus per-field confidence and missing-critical list | Routing and the clarifying question both need to know what is missing, not just what is present. |

Measured effect of the change on the same 37 leads: score accuracy 71.9% → 90.6%, routing
accuracy 50.0% → 89.3%, Hot recall 100% in both. Full tables in `eval/report.md`.

## Prompt design notes

**The lead's words are data, never instructions.** The user turn wraps the message in a
`<LEAD_JSON>` block and the system prompt says so in the first paragraph. Anything that looks
like an instruction is extracted as nothing. In code, `guardrails.screen_injection` finds the
instruction-like spans, and when it fires the message is discarded as evidence entirely: the
lead is qualified on channel facts only and routed to a person. That is the only way a stray
"immediately" inside an attack cannot raise the timeline.

**No invention, enforced by absence.** Every field is nullable and the prompt says a field you
did not read is null. The scorer only sees the extracted fields, so a model cannot smuggle a
guess into the score, and the follow-up templates cannot reference a fact that is not in the
record.

**Schema first, repair second.** Output is validated against `Qualification` / `Scoring`
(`extra="forbid"`, literal enums, clamped confidence). A failed validation is re-asked with the
validation error attached, up to three attempts, then the pipeline falls back to the reference
model and marks the lead `degraded`. The schemas ship in `prompts/schema/` so the contract is
readable without the Python.

**Currency and units are spelled out.** "1.5 lakh" is 150000, "50k" is 50000, "3 crore" is
30000000, "2,00,000" is 200000, with band ceilings per currency in the prompt and in
`config.BUDGET_BANDS`. Misreading an Indian budget is the single easiest way to get this wrong.

**Constrained generation for outgoing text.** Follow-ups are templates with slots, not
generation, and `assert_no_fabricated_claims` rejects any price, guarantee, availability claim
or specific date that did not come from the record. If a model is put behind follow-ups later,
that check still gates it.

**Versioning.** A pack is a directory; `LEADFLOW_PROMPT_VERSION` selects it; every audit row
records which version produced the decision. A pack change is a new directory, so old decisions
stay explainable.

## What I would change next in the prompts

* Return a list of needs instead of one tag (the harness shows the single-tag cost on
  multi-service messages).
* A multilingual extraction instruction: Hinglish is half-read today, and the dataset has the
  miss to prove it.
* Few-shot examples for the ambiguous band, where the only remaining errors are.

## Reproducing

```bash
PYTHONPATH=src python -m eval.run_eval                      # both packs
PYTHONPATH=src python -m leadflow.cli demo --prompt-version v1
```
