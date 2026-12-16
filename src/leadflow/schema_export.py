"""Export the JSON Schemas the prompts refer to.

The prompt pack ships schemas next to the prompts so a reviewer can read the
contract the model is held to, and so a non-Python caller can validate the same
output. Regenerate with:  python -m leadflow.schema_export
"""

from __future__ import annotations

import json
from pathlib import Path

from .models import Qualification, Scoring

SCHEMA_DIR = Path(__file__).parent / "prompts" / "schema"


def export() -> list[Path]:
    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    written = []
    for name, model in (("qualification.schema.json", Qualification), ("score.schema.json", Scoring)):
        path = SCHEMA_DIR / name
        path.write_text(json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    for written in export():
        print(f"wrote {written}")
