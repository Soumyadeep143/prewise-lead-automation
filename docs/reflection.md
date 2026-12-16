# Reflection

**What works.** The five stages run end to end with no keys and no network, and the split between
model judgement and code-side decisions is the part I would keep. The model reads a messy message;
code decides whether anything goes out. That is why the injection cases cannot do damage, why the
message cap and opt-out are real rather than requested, and why every decision can be explained
after the fact from the audit log.

**What is not proven.** The evaluation ran on the deterministic reference model, not on a hosted
LLM, because there was no API key in the environment I built this in. So the 90.6% score accuracy
and 100% Hot recall measure the rubric, the guards and the workflow, not a frontier model's reading
of a messy message. The OpenAI-compatible path is implemented and the schema-repair path is tested,
but its accuracy is unmeasured. That is the first thing I would run with a key, and the harness
needs no code change to do it.

**Where it fails, honestly.** Three of 31 leads are misclassified, all Warm read as Cold: a Spanish
enquiry, "we might need something for our shop", and a message with typos in both the service and
the budget. The first two are the reference model's English-only, keyword-shaped blindness; the
third is the clearest argument for the real model. There is also a product gap the harness exposed:
a contactable lead with low confidence and a Cold score is parked silently, and one of those was a
real enquiry. The next version sends one question instead.

**Cost and latency.** Measured pipeline overhead is about 1 ms per lead with the reference model.
The tokens are real even though the price is not: 1,456 prompt and 349 completion tokens per lead,
which is roughly $0.0004 per lead at gpt-4o-mini list prices, or 43 cents per thousand leads. With
a hosted model I would expect one to three seconds per lead for the two calls; I have not measured
that and I am not claiming it. The cost is not the constraint at this deal size. Latency is, because
a first reply that takes a minute is already worse than the person it replaced.

**What I would do next, in order.**

1. Run the harness on a hosted model and a second model, and put both against the same 37 leads.
   The comparison table already has the shape for it.
2. Replace silent parking with a single clarifying question for contactable low-confidence leads,
   and measure the reply rate rather than guessing it.
3. Grow the dataset to a few hundred cases with real anonymised enquiries, especially Hot leads
   whose urgency is implied rather than stated, which is where recall would break first.
4. Multilingual extraction, starting with Hinglish, because that is what Indian Instagram traffic
   looks like.
5. Feed closed outcomes back into the rubric: if humans consistently override a signal, the weight
   is wrong and the data already exists in the handover queue.

**What I would defend in the walkthrough.** That a deterministic fallback is worth its extra path,
because a lead must never be dropped when a provider is down. That guards belong in code and may
only demote, because a prompt is a request and a guard is a guarantee. And that a repeated enquiry
should merge without re-running the workflow, because the alternative risks a second automated
message to the same person.
