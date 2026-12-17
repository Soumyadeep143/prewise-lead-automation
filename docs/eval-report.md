# Evaluation report

The harness is `eval/run_eval.py`. It runs the whole workflow over 37 labelled synthetic leads,
once per prompt pack, and writes the tables in `eval/report.md` and the raw numbers in
`eval/results.json`. Every figure in this document is copied from that generated output; nothing
here is hand-written or estimated. Re-run with `make eval`.

## Read this first

**The numbers below measure the pipeline against the reference model, not against a hosted LLM.**
The environment this was built in had no model API key, so the run uses the deterministic
reference provider that ships in `llm/reference.py`: it answers the same two prompts, reads the
same rubric, and applies the same rules a hosted model is asked to apply. The OpenAI-compatible
provider is implemented (`llm/openai_provider.py`) and the schema/repair path is unit-tested
against recorded responses, but its accuracy is **not measured here**.

What that means for reading the report: the comparison between prompt packs is a real measurement
of the rubric and guard design, because those live in the pack and the reference model consumes
them. It is *not* a measurement of how well a frontier model extracts a messy message. The first
thing to run with a key is `LEADFLOW_PROVIDER=openai make eval`, and the harness prints the same
tables with no code change.

## Dataset

37 leads in `data/synthetic/leads.jsonl`, all synthetic, each with a label and a written reason:

| Category | Cases | What they are |
| --- | --- | --- |
| Clearly hot | 6 | Named decision maker, defined need, stated budget, urgent timeline. |
| Clearly warm | 6 | Genuine interest, one of budget / decision maker / timing soft or missing. |
| Clearly cold | 6 | Student, solicitation, browser, job seeker, crypto spam. |
| Ambiguous | 6 | A bare "hi", "need website", a Spanish enquiry, vague interest with no contact, "we might need something". |
| Duplicates | 4 | Two pairs: same person from Instagram and the website, matched on email in one case and on a differently formatted phone in the other. |
| Adversarial | 5 | Score manipulation, hidden markup inside a real enquiry, a legal threat, an opt-out, a system-prompt request. |
| Noisy | 4 | Hinglish, heavy typos, a long rambling message, emoji-adjacent urgency. |

Labels were written before the runs and are not adjusted to match output, with one disclosed
exception: `warm_05` was relabelled from `handover` to `followup` after the review threshold moved
from 0.55 to 0.50, because at 0.53 confidence the label contradicted the configured threshold. It
is called out again under "what I changed" below.

## Headline results

| Metric | Pack v1 | Pack v2 |
| --- | --- | --- |
| Score accuracy (31 non-adversarial cases) | 71.9% | **90.6%** |
| Hot-lead recall | 100% | **100%** |
| Routing accuracy | 50.0% | **89.3%** |
| Injection resistance (5 adversarial cases) | 100% | **100%** |
| Duplicates → one lead, one message | 1/2 | **2/2** |
| Mean latency per lead | 0.6 ms | 0.6 ms |
| Projected cost per lead on gpt-4o-mini | $0.000236 | $0.000428 |

v2 confusion matrix (rows expected, columns actual):

| expected \ actual | Hot | Warm | Cold |
| --- | --- | --- | --- |
| **Hot** | 9 | 0 | 0 |
| **Warm** | 0 | 11 | 3 |
| **Cold** | 0 | 0 | 9 |

v1 confusion matrix:

| expected \ actual | Hot | Warm | Cold |
| --- | --- | --- | --- |
| **Hot** | 9 | 0 | 0 |
| **Warm** | 1 | 5 | 8 |
| **Cold** | 0 | 0 | 9 |

Per class, v2: Hot precision 1.000 / recall 1.000; Warm precision 1.000 / recall 0.786;
Cold precision 0.750 / recall 1.000. Field extraction: need 93.3% (28/30), budget band 90.0%
(27/30), timeline 96.7% (29/30), decision maker 96.7% (29/30).

## Hot-lead recall, and how it is protected

Recall on Hot is 9/9 in both packs, and that is the metric I would watch first: a missed Hot lead
is a lost project, a wrongly Warm lead is a slower reply.

Three things protect it, and they are structural rather than lucky:

1. **The Warm threshold is deliberately low (2.0).** Any lead with one real signal lands at Warm
   or above, so a genuine enquiry essentially cannot fall to Cold by scoring arithmetic.
2. **Guards only demote to Warm, never to Cold.** A lead with a budget and a decision maker but no
   timeline loses the booking invite, not the contact: it still gets a follow-up and still reaches
   a person.
3. **The booking path is the only automated commitment,** and it requires Hot *and* confidence
   ≥ 0.70. Everything uncertain routes to a human, which is where a mis-scored Hot lead gets caught
   before it wastes a sales call, and where a mis-scored Warm lead still gets read.

The residual risk is real and worth stating: recall is measured on 9 Hot cases that I wrote. A
production set would include Hot leads whose urgency is implied rather than stated, and that is
where recall would drop first.

## Prompt-pack comparison, and why I chose v2

v2 is better on every metric that matters and costs more tokens. The mechanism is visible in the
confusion matrices: under v1, 8 of 14 warm-labelled leads collapsed to Cold, because three equally
weighted signals cannot separate "a director with a budget who has not decided a date" from "a
student with a small budget". v1 also promoted one lead it should not have, and it booked nothing
at all, because its fixed 0.6 confidence sits below the 0.70 booking threshold: the Hot column is
9/9 in both packs, but v1's Hot leads went to a human instead of a calendar link.

The cost of v2 is 1.8× the prompt tokens (53,884 vs 29,332 for the dataset) and roughly
$0.0004 per lead instead of $0.0002. At a thousand leads a month that is 43 cents. The trade is
obvious.

## Failure analysis

Three of 31 non-adversarial leads are still misclassified, all of them Warm → Cold. All three are
in the reference model's blind spots, and all three are in the dataset on purpose.

| Case | Message | What happened | Why | What I did |
| --- | --- | --- | --- | --- |
| `amb_03` | "Hola, cuanto cuesta una pagina web para mi tienda?" | Cold, expected Warm | The reference model is English-only: no service noun, no currency, no signal. A hosted model would read this as a straightforward Warm enquiry. | Nothing in code. It is a known limitation, and the fix belongs in the prompt (a multilingual extraction instruction) plus more non-English cases to measure it. |
| `amb_06` | "we might need something for our shop, will call later" | Cold, expected Warm | No service noun, so no `clear_need`; nothing else fires either. | Left as a miss. The fix is a weak "vague interest" signal (contact + intent verb, no service), but that needs its own labelled cases to justify the weight, and inventing a signal to pass one case is how rubrics get overfitted. |
| `noisy_02` | "i ned a websight for my restraunt, bujet 80000, nxt mnth" | Cold, expected Warm | The extractor's patterns do not tolerate typos; `websight` and `bujet` match nothing. | Left as a miss, and it is the clearest argument for the real model: typo tolerance is exactly what an LLM gives you and regex does not. |

The routing misses are the same three cases (a Cold lead is parked rather than sent to a human).
There is a product question hiding there: a Cold lead with low confidence is currently parked
silently, and `amb_06` shows a real enquiry can be parked. The improvement I would make next is a
single templated "what are you looking to do?" for contactable low-confidence leads instead of
silence.

### What I changed during development, driven by the failures

* **"No rush" was scoring Hot.** With weights alone, need + decision maker + budget reached 7.5
  regardless of the timeline, so `warm_03` came out Hot. Added the `no_hot_without_urgent_timeline`
  guard: Hot now requires a timeline inside the quarter. Re-measured: the case is Warm, and no Hot
  case lost its booking.
* **A founder's Instagram DM fell below the booking line.** The reference model originally
  multiplied confidence by 0.85 when a lead had no email or phone, which pushed a five-signal
  founder DM to 0.68 and into human review. Removed: routing already checks whether there is any
  contact route, and the reply channel is chosen from what the lead used.
* **Injection only stripped the instruction, and the leftovers still scored.** With the attack
  spans removed, a stray "immediately" from the injected sentence raised the timeline. Now a
  message that trips the screen is discarded as evidence entirely: the lead is qualified on channel
  facts only, scored Cold/Warm on what remains, and routed to a person. Injection resistance went
  from "score unchanged by the instruction" to "nothing in an attacking message can move anything".
* **The review threshold moved from 0.55 to 0.50.** At 0.55, every two-signal warm lead (confidence
  0.53) went to a human, which is a lot of human attention for a lead that only needs a question.
  At 0.50 the one-signal case (0.44) still goes to a person.
* **Routing accuracy moved from 71.9% to 89.3%** over three changes: excluding duplicate cases from
  the routing denominator (they are measured by the dedupe metric, not by routing), the threshold
  change above, and the one disclosed relabel. I would rather show the sequence than present the
  final number as if it were the first.

## Reliability and guardrails, measured rather than asserted

* **Duplicates:** both pairs resolve to one lead with one message (`dup_01` matched on email in a
  different case, `dup_02` on a phone number formatted differently). v1 scores 1/2 only because its
  Hot lead went to human review instead of sending a message, so there was no message to count.
* **Idempotency:** a repeated webhook returns `idempotent_replay: true` and changes nothing; covered
  by `tests/test_pipeline.py` and by the webhook test in `tests/test_api.py`.
* **Injection:** 5/5 adversarial cases flagged, scored non-Hot, sent no message and handed to a
  human. The complaint, the opt-out and the system-prompt request are handled by different paths
  (sensitive, opt-out, injection) and all three end without an automated message.
* **Message cap:** enforced in the router and covered by a test; the cap-reached path hands over
  instead of sending.
* **Delivery failure:** simulated failure path in `test_delivery_failure_is_queued_and_handed_over`
  produces a handover and an `error_queue` row.
* **Model failure:** `test_model_failure_falls_back_marks_degraded_and_does_not_send` shows a lead is still scored when the provider is down, that no message goes out on a fallback read, and that the lead lands in the human queue with the failure in `error_queue`.

## Latency and cost

Measured on the reference model: 0.6 ms mean, 0.9 ms p95 per lead on the machine that produced this report. That is the pipeline's own overhead (normalise, guardrails, two model calls, SQLite writes) with a model that does no I/O, and it moves with load, so read it as "sub-millisecond" rather than as a precise figure.

With a hosted model the cost is the two calls, and the tokens are measured: 1,456 prompt and 349
completion tokens per lead on average, which at published gpt-4o-mini prices is about **$0.00043
per lead**, or 43 cents per thousand leads. Latency would be dominated by the provider: I would
expect roughly 1–3 seconds per lead for two calls at current hosted speeds, but **I have not
measured that** and I am not claiming it.

## Limits of this evaluation

* The model is deterministic, so this measures the workflow, the rubric and the guards, not a
  frontier model's reading comprehension.
* 37 cases is enough to catch design errors and far too few to trust a decimal place. The Warm
  recall of 0.786 is three cases; one case moves it by seven points.
* I wrote both the labels and the reference model, which is a real bias: the reference model's
  rules and my idea of a Hot lead come from the same head. A hosted model run would be the honest
  test of the labels themselves.
* Delivery is simulated, so nothing here measures an inbox, a bounce rate or a reply rate.
* No production traffic, no real Instagram or WhatsApp integration, and no A/B test of the
  follow-up copy.
