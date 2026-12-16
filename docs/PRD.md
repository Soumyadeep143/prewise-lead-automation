# Mini PRD: agentic lead automation

**Problem.** Enquiries arrive on Instagram and the website. One person reads each one, decides
whether it is worth chasing, retypes the details into a sheet, and often gets to it the next day.
Hot leads go cold in the queue, the same person is entered twice from two channels, and nobody can
say afterwards why a lead was or was not chased.

**What this builds.** A five-stage workflow that does the reading, the extraction, the scoring and
the first reply, and puts a person in the loop exactly where judgement or risk requires it.

## Users

| User | What they need from it |
| --- | --- |
| **Sales lead (primary)** | The good leads at the top of the morning, with the reason they are good, and nothing sent on their behalf that they would not have sent. |
| **Founder / owner** | Confidence that no enquiry is lost, that no prospect was promised a price, and that the reply rate is measurable. |
| **The lead (indirect)** | A relevant, prompt reply on the channel they used, with an easy way out ("reply STOP"). |

## Automated vs human

| Automated | Handed to a person |
| --- | --- |
| Reading the message and extracting need, budget, timeline, decision maker, company. | Anything sensitive: complaints, legal threats, abuse, requests for a human, health or minor context. |
| De-duplicating a person across channels. | Any lead where the evidence is thin (confidence below 0.50) and the next step would be contact. |
| Scoring Hot / Warm / Cold with a reason and confidence. | A Hot lead below the booking confidence line (0.70): a person confirms before a calendar link goes out. |
| Booking invite to a Hot lead, clarifying questions to a Warm lead, one nurture to a Cold lead. | Any lead with no usable contact route. |
| Enforcing the message cap (3), opt-outs, and the claim check on outgoing text. | A lead that trips the injection screen, and any delivery that failed after retries. |
| Logging every stage for audit. | Deciding what to do next on every handed-over lead. |

The deliberate asymmetry: automation may read everything and say little; a person says anything.

## Success metrics

| Metric | Definition | Target after four weeks |
| --- | --- | --- |
| **Speed-to-lead** | Median minutes from enquiry to first outbound message, in business hours. | Under 5 minutes (today: next working day). |
| **Hot-lead capture rate** | Hot leads that received a booking invite or a human call within one hour ÷ Hot leads scored. | ≥ 95%. |
| **Handover acceptance rate** | Handovers a salesperson accepts as worth working ÷ handovers created. | ≥ 70%. Below 60% means the escalation rules are too eager and are costing attention. |
| **Hot precision** | Hot leads that a human agrees were Hot ÷ Hot leads. | ≥ 85%. Protects the salesperson's trust in the queue. |
| **False-Cold rate** | Leads a human rescues from Cold or nurture ÷ leads scored Cold. | ≤ 5%. This is the failure that loses money quietly. |
| **Duplicate rate** | Leads merged ÷ leads created from all channels. | Reported, not targeted: a high number is fine if the merges are correct. |
| **Opt-out compliance** | Messages sent to opted-out leads. | Zero. Non-negotiable. |

## Risks

| Risk | Impact | Mitigation in this build |
| --- | --- | --- |
| A model invents a price, date or capability in a follow-up | Reputational and commercial damage. | Follow-ups are approved templates, filled only from the record, and pass a claim check that rejects prices, guarantees, availability claims and specific dates. |
| A lead message manipulates the model into a Hot score | A wasted call at best, a bad reply at worst. | Injection screening before any model call; an attacking message is discarded as evidence and routed to a person; guards can only demote. |
| A Hot lead is missed | Lost revenue, the worst failure mode for a small business. | Low Warm threshold, guards demote to Warm not Cold, every uncertain lead reaches a person, and Hot recall is a tracked eval metric. |
| Wrong merge destroys a lead's history | Lost context, duplicate outreach to one person. | Conservative identity keys (no fuzzy matching); a missed merge is visible and fixable, a false merge is not. |
| Personal data ends up in logs | Compliance and trust. | Logs store masked text; only the minimum fields are extracted; opt-out is a terminal state. |
| Message cap or opt-out bypassed by a retry | Spam to a real person. | Enforced in code, unique dedupe key per message, both covered by tests. |
| Cold start: the first enquiry after a quiet period is slow | A slow first reply is a lost lead. | Not solved here; would be an always-warm instance or a queue with a retry, and it is on the next-steps list. |

## Scope and non-goals

**In scope:** two channel adapters, extraction, CRM record with history, scoring with a documented
rubric, routing with a human queue, templated follow-ups with a claim check, retries and an error
queue, an audit log, a labelled evaluation harness, a webhook receiver.

**Not in scope:** a real Meta/WhatsApp integration (business approval needed), a UI, calendar
booking that holds a slot, multi-language extraction, multi-tenant auth, and a feedback loop from
closed deals back into scoring. Each of those is a next step, in that order, in the reflection.
