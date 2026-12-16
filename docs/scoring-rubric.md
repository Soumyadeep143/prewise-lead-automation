# Scoring rubric

One page. This is the definition the prompt pack carries and the code enforces; the two must
not drift, so the weights below appear once, inside `src/leadflow/prompts/v2/score.md`, and
`src/leadflow/agents/scorer.py` reads them from there.

## What each score means to a services business

| Score | Means | What happens |
| --- | --- | --- |
| **Hot** | A buyer with a defined need, a budget that can cover the work, a decision maker in the conversation, and a timeline inside this quarter. A salesperson should be talking to them today. | Booking invite sent automatically. |
| **Warm** | Real interest, but at least one of budget, decision maker or timing is missing or soft. Worth one good follow-up, not a chase. | Clarifying questions, or a personalised follow-up. |
| **Cold** | Not a buyer now: a learner, a solicitation, a browser, out of scope, or too little information to tell. | One low-touch nurture, or parked. |

## Signals and weights

| Signal | Weight | How it is read |
| --- | --- | --- |
| `clear_need` | +2.0 | A service the business sells: website, app, AI automation, dashboard, design, SEO. |
| `named_decision_maker` | +2.0 | The sender says they decide (founder, owner, director, head of X, "my company"). |
| `budget_stated` | +2.5 | A number in the lead's own currency. Highest weight because a stated budget is the strongest single predictor that a services deal is real. |
| `timeline_now` | +2.0 | Within about two weeks, or "urgent", "asap", "this month". |
| `timeline_quarter` | +1.0 | Up to about ninety days, or "next quarter". |
| `business_context` | +1.0 | A company or a location: there is an organisation behind the message. |
| `student_or_learner` | −3.0 | Student, final year, college project, wants mentoring. |
| `spam_or_solicitation` | −4.0 | Someone selling to us, crypto, backlinks, "we offer SEO services". The heaviest negative: these are the messages that waste the most time. |
| `just_browsing` | −2.0 | "Just looking", "gathering information", "no budget yet". |
| `out_of_scope` | −3.0 | Jobs, resumes, free work, donations. |

**Thresholds:** total ≥ **6.0** is Hot; ≥ **2.0** is Warm; below that is Cold.

## Guards (code, applied after the model)

A guard can only lower a score. They encode what the weights cannot: some combinations are
simply not a call-this-week lead.

* `no_hot_without_budget`: budget band "unclear" → at most Warm.
* `no_hot_without_decision_maker`: no named decision maker → at most Warm.
* `no_hot_without_urgent_timeline`: timeline "unknown" or "later" → at most Warm. "No rush" is not Hot.
* `cold_on_spam`, `cold_on_out_of_scope`: the matching negative signal → Cold, whatever else is present.

## Confidence

Confidence describes the evidence, not the lead's enthusiasm: it is
`min(0.95, 0.35 + 0.09 × positive signals)`, capped at 0.85 when a negative signal fired.
That means four positive signals give 0.71 and five give 0.80. Routing uses it:

* below **0.50**: a Warm or Hot lead goes to a human, because the next step is contact;
* below 0.50 and Cold: parked, because the cost of being wrong is a missed nurture;
* Hot needs **≥ 0.70** to receive a booking invite automatically, otherwise a human confirms.

## Worked examples

| Lead | Signals | Total | Score |
| --- | --- | --- | --- |
| "I'm the founder of Nimbus Dental, we need a website with booking, budget 2 lakh, launching this month" (Bengaluru) | need 2 + DM 2 + budget 2.5 + now 2 + context 1 | 9.5 | Hot, confidence 0.80 → booking invite |
| "We need a mobile app, budget 4 lakh, timeline next quarter" (no decision maker) | need 2 + budget 2.5 + quarter 1 + context 1 | 6.5 | **capped to Warm** by `no_hot_without_decision_maker` |
| "We need a dashboard, probably next quarter, budget not finalised" (company given) | need 2 + quarter 1 + context 1 | 4.0 | Warm, confidence 0.62 → clarifying questions |
| "I run my own studio, we need a redesign, budget 60,000, no rush" | need 2 + DM 2 + budget 2.5 + context 1 | 7.5 | **capped to Warm** by `no_hot_without_urgent_timeline` |
| "final year student, need help with my project" | student −3 | −3.0 | Cold, confidence 0.35 → parked |
| "We offer SEO services at the lowest price" | need 2 + spam −4 | −2.0 | Cold, forced by `cold_on_spam` |

## Why this fits a services business

The deal sizes are small and the sales capacity is one or two people, so the cost asymmetry
runs the other way from enterprise lead scoring: a missed Hot lead is a lost five-figure
project, while a wrongly Hot lead costs thirty minutes on a call. That is why budget carries
the most weight, why the guards only ever demote, and why the booking threshold on confidence
is lower than the review threshold is high: it is better to send a scheduling link to a good
lead than to sit on it. It is also why spam is penalised harder than a student enquiry: a
learner occasionally becomes a customer, a link-building pitch never does.
