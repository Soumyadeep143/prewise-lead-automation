"""Command line: ingest a payload, run the demo, read the queue, inspect a lead."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .models import PipelineResult
from .normalize import PayloadError
from .pipeline import Pipeline
from .store import Store

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "data" / "sample_payloads"
DEMO_ORDER = [
    ("instagram", "instagram_hot.json"),
    ("website", "website_warm.json"),
    ("instagram", "instagram_cold.json"),
    ("website", "website_adversarial.json"),
]


def _pipeline(args) -> Pipeline:
    settings = Settings.from_env()
    version = getattr(args, "prompt_version", None)
    if version:
        settings = Settings(**{**settings.__dict__, "prompt_version": version})
    return Pipeline.build(settings=settings)


def _print_result(result: PipelineResult) -> None:
    flag = ""
    if result.duplicate:
        flag = "  [merged into existing lead]"
    elif result.idempotent_replay:
        flag = "  [idempotent replay, nothing re-sent]"
    conf = "-" if result.confidence is None else f"{result.confidence:.2f}"
    print(
        f"  lead {result.lead_id}  score={result.score or '-':4} conf={conf:<5} "
        f"action={result.action or '-':8} status={result.status.value:12} "
        f"msgs={result.messages_sent} handover={'yes' if result.handover_id else 'no':3} "
        f"{result.latency_ms:.0f} ms{flag}"
    )
    if result.sensitive_flags:
        print(f"    sensitive: {', '.join(result.sensitive_flags)}")
    if result.injection_flagged:
        print("    injection attempt detected: score left unchanged, routed to a human")


def cmd_ingest(args) -> int:
    pipeline = _pipeline(args)
    payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
    try:
        results = pipeline.process_payload(args.source, payload)
    except PayloadError as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        return 2
    for result in results:
        _print_result(result)
    return 0


def cmd_demo(args) -> int:
    pipeline = _pipeline(args)
    print(f"prompt pack {pipeline.pack.version}, provider {pipeline.settings.provider}, db {pipeline.settings.db_path}\n")
    for source, name in DEMO_ORDER:
        path = SAMPLE_DIR / name
        print(f"{name}  ({source})")
        payload = json.loads(path.read_text(encoding="utf-8"))
        for result in pipeline.process_payload(source, payload):
            _print_result(result)
            lead = pipeline.store.get_lead(result.lead_id) or {}
            print(f"    reason: {lead.get('score_reason')}")
            for message in pipeline.store.messages(result.lead_id):
                first_line = message["body"].splitlines()[0] if message["body"] else ""
                print(f"    sent [{message['template_id']}] via {message['channel']} -> {message['status']}")
                print(f"      {first_line}")
            for handover in [h for h in pipeline.store.review_queue() if h['lead_id'] == result.lead_id]:
                print(f"    handover ({handover['priority']}): {handover['reason']}")
                print(f"      next step: {handover['suggested_next_step']}")
        print()
    queue = pipeline.store.review_queue()
    print(f"human review queue: {len(queue)}")
    for row in queue:
        print(f"  {row['priority']:6} {row['lead_id']} {row['reason']}")
    return 0


def cmd_review(args) -> int:
    store = Store(Settings.from_env().db_path)
    queue = store.review_queue()
    if not queue:
        print("review queue is empty")
        return 0
    for row in queue:
        print(f"{row['priority']:6} {row['lead_id']}  score={row['score']} conf={row['confidence']}  {row['reason']}")
        print(f"       {row['suggested_next_step']}")
    return 0


def cmd_show(args) -> int:
    store = Store(Settings.from_env().db_path)
    lead = store.get_lead(args.lead_id)
    if not lead:
        print("no such lead", file=sys.stderr)
        return 1
    print(json.dumps(lead, indent=2))
    print("\nactivity:")
    for activity in store.activities(args.lead_id):
        print(f"  {activity['ts']}  {activity['kind']:18} {json.dumps(activity['detail'])[:160]}")
    print("\nmessages:")
    for message in store.messages(args.lead_id):
        print(f"  {message['ts']}  {message['template_id']:18} {message['status']}")
    return 0


def cmd_audit(args) -> int:
    store = Store(Settings.from_env().db_path)
    for row in store.audit(args.lead_id):
        print(f"{row['ts']} {row['stage']:14} model={row['model']} prompt={row['prompt_version']} "
              f"decision={row['decision']} action={row['action']}")
        print(f"    input: {row['input_masked']}")
        if row["output_json"]:
            print(f"    output: {row['output_json'][:400]}")
    return 0


def cmd_errors(args) -> int:
    store = Store(Settings.from_env().db_path)
    rows = store.error_queue(include_resolved=args.all)
    if not rows:
        print("error queue is empty")
        return 0
    for row in rows:
        print(f"{row['ts']} {row['stage']:10} {row['error_class']:22} lead={row['lead_id']} "
              f"attempts={row['attempts']} next={row['next_retry_at']}")
        print(f"    {row['payload_masked'][:200]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="leadflow", description="Agentic lead automation")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="process one raw payload")
    ingest.add_argument("--source", required=True, choices=["instagram", "website"])
    ingest.add_argument("--file", required=True)
    ingest.add_argument("--prompt-version", default=None)
    ingest.set_defaults(func=cmd_ingest)

    demo = sub.add_parser("demo", help="run the four demo leads end to end")
    demo.add_argument("--prompt-version", default=None)
    demo.set_defaults(func=cmd_demo)

    review = sub.add_parser("review", help="show the human review queue")
    review.set_defaults(func=cmd_review)

    show = sub.add_parser("show", help="show one lead with its history")
    show.add_argument("--lead-id", required=True)
    show.set_defaults(func=cmd_show)

    audit = sub.add_parser("audit", help="show the audit trail for one lead")
    audit.add_argument("--lead-id", required=True)
    audit.set_defaults(func=cmd_audit)

    errors = sub.add_parser("errors", help="show the error queue")
    errors.add_argument("--all", action="store_true")
    errors.set_defaults(func=cmd_errors)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
