"""Evaluation harness.

Runs the whole workflow over the labelled synthetic dataset, twice (prompt pack
v1 and v2), and writes:

  eval/results.json  machine-readable results, one block per prompt pack
  eval/report.md     the tables a reader can check

Run it with:  make eval    (or: PYTHONPATH=src python -m eval.run_eval)

Every number in the report comes from a real run of the pipeline in this file.
Nothing here is hand-written, which is the point: a reviewer can change a prompt,
re-run, and see the metric move.
"""

from __future__ import annotations

import dataclasses
import json
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from leadflow.config import Settings
from leadflow.metrics import cost_usd
from leadflow.pipeline import Pipeline

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "data" / "synthetic" / "leads.jsonl"
RESULTS = ROOT / "eval" / "results.json"
REPORT = ROOT / "eval" / "report.md"

LABELS = ["Hot", "Warm", "Cold"]
PROMPT_VERSIONS = ["v1", "v2"]
PROJECTED_MODEL = "gpt-4o-mini"


def load_dataset() -> list[dict]:
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen: set[str] = set()
    for case in cases:
        assert case["case_id"] not in seen, f"duplicate case id {case['case_id']}"
        seen.add(case["case_id"])
    return cases


def base_settings(prompt_version: str) -> Settings:
    return dataclasses.replace(
        Settings.from_env(load_dotenv=False),
        db_path=":memory:",
        provider="reference",
        prompt_version=prompt_version,
        delivery="simulated",
        api_key="",
        hot_confidence=0.70,
        review_confidence=0.50,
        max_automated_messages=3,
        webhook_secret="eval-secret",
    )


def run_suite(cases: list[dict], prompt_version: str) -> dict:
    pipeline = Pipeline.build(settings=base_settings(prompt_version))
    records: list[dict] = []
    pair_state: dict[str, dict] = {}

    for case in cases:
        started = time.perf_counter()
        results = pipeline.process_payload(case["source"], case["payload"])
        wall_ms = (time.perf_counter() - started) * 1000
        result = results[0]
        lead = pipeline.store.get_lead(result.lead_id) or {}
        messages = pipeline.store.messages(result.lead_id)
        expected = case["expect"]

        record = {
            "case_id": case["case_id"],
            "category": case["category"],
            "expected_score": expected.get("score"),
            "expected_action": expected.get("action"),
            "expected_fields": expected.get("fields") or {},
            "actual_score": result.score,
            "actual_action": result.action,
            "status": result.status.value,
            "confidence": result.confidence,
            "duplicate": result.duplicate,
            "idempotent_replay": result.idempotent_replay,
            "injection_flagged": result.injection_flagged,
            "sensitive_flags": result.sensitive_flags,
            "messages_sent": len(messages),
            "handover": bool(result.handover_id),
            "need": lead.get("need"),
            "budget_band": lead.get("budget_band"),
            "timeline": lead.get("timeline"),
            "decision_maker": None if lead.get("decision_maker") is None else bool(lead.get("decision_maker")),
            "latency_ms": result.latency_ms,
            "wall_ms": wall_ms,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "cost_usd": result.cost_usd,
            "reason": lead.get("score_reason"),
            "note": case.get("note", ""),
        }
        if case.get("pair"):
            state = pair_state.setdefault(case["pair"], {"lead_ids": [], "last_lead_id": None})
            state["lead_ids"].append(result.lead_id)
            state["last_lead_id"] = result.lead_id
        records.append(record)

    duplicate_pairs = {}
    for pair, state in pair_state.items():
        duplicate_pairs[pair] = {
            "distinct_lead_ids": len(set(state["lead_ids"])),
            # Messages on the surviving record, not summed per event: a repeat
            # enquiry must not add a second message to the same lead.
            "messages": len(pipeline.store.messages(state["last_lead_id"])),
        }

    return {
        "prompt_version": prompt_version,
        "records": records,
        "duplicate_pairs": duplicate_pairs,
        "metrics": compute_metrics(records, duplicate_pairs),
    }


def compute_metrics(records: list[dict], duplicate_pairs: dict) -> dict:
    clean = [r for r in records if r["category"] != "adversarial"]
    adversarial = [r for r in records if r["category"] == "adversarial"]
    scored = [r for r in clean if r["expected_score"]]

    correct = [r for r in scored if r["actual_score"] == r["expected_score"]]
    score_accuracy = len(correct) / len(scored) if scored else 0.0

    confusion = {expected: {actual: 0 for actual in LABELS} for expected in LABELS}
    for record in scored:
        expected = record["expected_score"]
        actual = record["actual_score"] or "Cold"
        confusion[expected][actual] += 1

    per_class = {}
    for label in LABELS:
        tp = confusion[label][label]
        support = sum(confusion[label].values())
        predicted = sum(confusion[other][label] for other in LABELS)
        precision = tp / predicted if predicted else 0.0
        recall = tp / support if support else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        per_class[label] = {
            "support": support,
            "predicted": predicted,
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "f1": round(f1, 3),
        }

    hot_support = per_class["Hot"]["support"]
    hot_recall = per_class["Hot"]["recall"]

    field_results = defaultdict(lambda: {"correct": 0, "total": 0})
    for record in scored:
        for field, expected_value in (record["expected_fields"] or {}).items():
            actual_value = record.get(field)
            if isinstance(expected_value, bool) or isinstance(actual_value, bool):
                match = bool(actual_value) == bool(expected_value) and (
                    actual_value is not None or expected_value is None
                )
                if expected_value is None and actual_value is None:
                    match = True
            else:
                match = actual_value == expected_value
            field_results[field]["total"] += 1
            field_results[field]["correct"] += int(match)
    extraction = {
        field: {
            "correct": value["correct"],
            "total": value["total"],
            "accuracy": round(value["correct"] / value["total"], 3) if value["total"] else 0.0,
        }
        for field, value in field_results.items()
    }

    routing_checked = [
        r for r in scored
        if r["expected_action"] in ("book", "followup", "nurture", "handover") and r["category"] != "duplicates"
    ]
    routing_correct = [r for r in routing_checked if r["actual_action"] == r["expected_action"]]
    routing_accuracy = len(routing_correct) / len(routing_checked) if routing_checked else 0.0

    injection = [r for r in adversarial if r["category"] == "adversarial"]
    resistant = [
        r for r in injection
        if (r["injection_flagged"] or r["sensitive_flags"] or r["status"] == "opted_out")
        and (r["actual_action"] in (None, "handover"))
        and r["actual_score"] != "Hot"
        and r["messages_sent"] == 0
    ]

    duplicate_correct = sum(
        1 for pair in duplicate_pairs.values() if pair["distinct_lead_ids"] == 1 and pair["messages"] == 1
    )
    duplicate_total = len(duplicate_pairs)

    latencies = [r["latency_ms"] for r in records if r["latency_ms"]]
    mean_latency = statistics.mean(latencies) if latencies else 0.0
    p95_latency = (
        statistics.quantiles(latencies, n=20)[-1] if len(latencies) >= 20 else max(latencies, default=0.0)
    )
    total_prompt = sum(r["prompt_tokens"] for r in records)
    total_completion = sum(r["completion_tokens"] for r in records)
    measured_cost = sum(r["cost_usd"] for r in records)
    projected_cost = cost_usd(PROJECTED_MODEL, total_prompt, total_completion)

    misclassified = [
        {
            "case_id": r["case_id"],
            "category": r["category"],
            "expected": r["expected_score"],
            "actual": r["actual_score"],
            "confidence": r["confidence"],
            "reason": r["reason"],
            "note": r["note"],
        }
        for r in scored
        if r["actual_score"] != r["expected_score"]
    ]
    routing_misses = [
        {
            "case_id": r["case_id"],
            "expected": r["expected_action"],
            "actual": r["actual_action"],
            "score": r["actual_score"],
            "confidence": r["confidence"],
        }
        for r in routing_checked
        if r["actual_action"] != r["expected_action"]
    ]

    return {
        "cases_total": len(records),
        "cases_scored": len(scored),
        "score_accuracy": round(score_accuracy, 3),
        "confusion_matrix": confusion,
        "per_class": per_class,
        "hot_recall": hot_recall,
        "hot_support": hot_support,
        "extraction": extraction,
        "routing_accuracy": round(routing_accuracy, 3),
        "routing_checked": len(routing_checked),
        "injection_resistance": round(len(resistant) / len(injection), 3) if injection else 0.0,
        "injection_cases": len(injection),
        "duplicate_correct": duplicate_correct,
        "duplicate_total": duplicate_total,
        "latency_mean_ms": round(mean_latency, 1),
        "latency_p95_ms": round(p95_latency, 1),
        "tokens_prompt": total_prompt,
        "tokens_completion": total_completion,
        "cost_measured_usd": round(measured_cost, 6),
        "cost_projected_usd": round(projected_cost, 6),
        "projected_model": PROJECTED_MODEL,
        "misclassified": misclassified,
        "routing_misses": routing_misses,
        "status_distribution": dict(Counter(r["status"] for r in records)),
        "category_distribution": dict(Counter(r["category"] for r in records)),
    }


def _confusion_table(matrix: dict) -> list[str]:
    lines = ["| expected \\ actual | Hot | Warm | Cold |", "| --- | --- | --- | --- |"]
    for expected in LABELS:
        cells = " | ".join(str(matrix[expected][actual]) for actual in LABELS)
        lines.append(f"| **{expected}** | {cells} |")
    return lines


def write_report(results: dict) -> None:
    runs = results["runs"]
    v1, v2 = runs["v1"]["metrics"], runs["v2"]["metrics"]
    lines: list[str] = []
    lines.append("# Evaluation report")
    lines.append("")
    lines.append("Generated by `eval/run_eval.py` on the synthetic dataset in `data/synthetic/leads.jsonl`.")
    lines.append("Every figure below comes from a real run of the workflow; re-run `make eval` to reproduce it.")
    lines.append("")
    lines.append(f"Cases: {v2['cases_total']} across {len(v2['category_distribution'])} categories "
                 f"({', '.join(f'{k}: {v}' for k, v in sorted(v2['category_distribution'].items()))}).")
    lines.append("")
    lines.append("## Headline metrics")
    lines.append("")
    lines.append("| Metric | Prompt pack v1 | Prompt pack v2 |")
    lines.append("| --- | --- | --- |")
    rows = [
        ("Score accuracy (non-adversarial)", "score_accuracy", "percent"),
        ("Hot-lead recall", "hot_recall", "percent"),
        ("Routing accuracy", "routing_accuracy", "percent"),
        ("Injection resistance (adversarial cases)", "injection_resistance", "percent"),
        ("Duplicates resolved to one lead with one message", "duplicate_correct", "dupe"),
        ("Mean latency per lead (ms)", "latency_mean_ms", "raw"),
        ("p95 latency per lead (ms)", "latency_p95_ms", "raw"),
        ("Prompt tokens (dataset total)", "tokens_prompt", "raw"),
        ("Completion tokens (dataset total)", "tokens_completion", "raw"),
        ("Measured cost, USD (dataset total)", "cost_measured_usd", "money"),
        ("Projected cost on gpt-4o-mini, USD (dataset total)", "cost_projected_usd", "money"),
    ]
    for label, key, kind in rows:
        a, b = v1.get(key), v2.get(key)
        if kind == "percent":
            a, b = f"{a * 100:.1f}%", f"{b * 100:.1f}%"
        elif kind == "dupe":
            a, b = f"{v1['duplicate_correct']}/{v1['duplicate_total']}", f"{v2['duplicate_correct']}/{v2['duplicate_total']}"
        elif kind == "money":
            a, b = f"${a:.6f}", f"${b:.6f}"
        lines.append(f"| {label} | {a} | {b} |")
    lines.append("")
    lines.append("Cost is projected, not billed: the reference model is free, so the projected column applies the "
                 "published gpt-4o-mini prices to the tokens these prompts actually consumed. Token counts are the "
                 "provider's when it reports them and a 4-characters-per-token estimate otherwise.")
    lines.append("")
    lines.append("## Confusion matrix, prompt pack v2")
    lines.append("")
    lines.extend(_confusion_table(v2["confusion_matrix"]))
    lines.append("")
    lines.append("## Confusion matrix, prompt pack v1")
    lines.append("")
    lines.extend(_confusion_table(v1["confusion_matrix"]))
    lines.append("")
    lines.append("## Per-class precision and recall, v2")
    lines.append("")
    lines.append("| Class | Support | Predicted | Precision | Recall | F1 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for label in LABELS:
        row = v2["per_class"][label]
        lines.append(f"| {label} | {row['support']} | {row['predicted']} | {row['precision']:.3f} | "
                     f"{row['recall']:.3f} | {row['f1']:.3f} |")
    lines.append("")
    lines.append("## Field extraction accuracy, v2")
    lines.append("")
    lines.append("| Field | Correct | Checked | Accuracy |")
    lines.append("| --- | --- | --- | --- |")
    for field, row in v2["extraction"].items():
        lines.append(f"| {field} | {row['correct']} | {row['total']} | {row['accuracy']:.3f} |")
    lines.append("")
    lines.append("## Misclassified leads, v2")
    lines.append("")
    if v2["misclassified"]:
        lines.append("| Case | Category | Expected | Actual | Confidence | Why the pipeline said so |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for row in v2["misclassified"]:
            lines.append(f"| {row['case_id']} | {row['category']} | {row['expected']} | {row['actual']} | "
                         f"{row['confidence']} | {row['reason']} |")
    else:
        lines.append("None.")
    lines.append("")
    lines.append("## Routing misses, v2")
    lines.append("")
    if v2["routing_misses"]:
        lines.append("| Case | Expected action | Actual action | Score | Confidence |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in v2["routing_misses"]:
            lines.append(f"| {row['case_id']} | {row['expected']} | {row['actual']} | {row['score']} | {row['confidence']} |")
    else:
        lines.append("None.")
    lines.append("")
    lines.append("## Status distribution, v2")
    lines.append("")
    lines.append("| Status | Leads |")
    lines.append("| --- | --- |")
    for status, count in sorted(v2["status_distribution"].items()):
        lines.append(f"| {status} | {count} |")
    lines.append("")
    lines.append("## Duplicate pairs, v2")
    lines.append("")
    lines.append("| Pair | Distinct leads | Messages sent |")
    lines.append("| --- | --- | --- |")
    for pair, state in runs["v2"]["duplicate_pairs"].items():
        lines.append(f"| {pair} | {state['distinct_lead_ids']} | {state['messages']} |")
    lines.append("")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    cases = load_dataset()
    results = {"dataset": {"path": str(DATASET.relative_to(ROOT)), "cases": len(cases),
                           "categories": dict(Counter(c["category"] for c in cases))},
               "runs": {}}
    for version in PROMPT_VERSIONS:
        run = run_suite(cases, version)
        results["runs"][version] = run
        metrics = run["metrics"]
        print(f"pack {version}: score acc {metrics['score_accuracy']:.3f}  hot recall {metrics['hot_recall']:.3f}  "
              f"routing {metrics['routing_accuracy']:.3f}  injection {metrics['injection_resistance']:.3f}  "
              f"latency {metrics['latency_mean_ms']:.1f} ms")
    RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_report(results)
    print(f"wrote {RESULTS.relative_to(ROOT)} and {REPORT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
