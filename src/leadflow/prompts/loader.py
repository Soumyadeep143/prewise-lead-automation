"""Prompt pack loader.

A pack is a version directory with two system prompts (qualify, score) and a
machine-readable rubric embedded in the score prompt between RUBRIC_JSON markers.
The rubric travels inside the prompt on purpose: the model reads the same weights
the code applies, so there is one definition of "Hot", not two that drift apart.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..models import NormalizedLead, Qualification

PROMPT_DIR = Path(__file__).parent
PROMPT_VERSIONS = tuple(sorted(p.name for p in PROMPT_DIR.iterdir() if p.is_dir() and p.name.startswith("v")))

_RUBRIC_RE = re.compile(r"<RUBRIC_JSON>\s*(.*?)\s*</RUBRIC_JSON>", re.DOTALL)


@dataclass(frozen=True)
class PromptPack:
    version: str
    qualify_system: str
    score_system: str
    rubric: dict

    def qualify_user(self, lead: NormalizedLead) -> str:
        payload = {
            "task": "qualify",
            "source": lead.source.value,
            "text": lead.message_text,
            "known_fields": {
                "name": lead.contact.name,
                "email": lead.contact.email,
                "phone": lead.contact.phone,
                "handle": lead.contact.instagram_handle,
                "company": lead.contact.company,
                "location": lead.contact.location,
            },
            "channel_meta": lead.channel_meta,
        }
        return "<LEAD_JSON>\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n</LEAD_JSON>"

    def score_user(self, lead: NormalizedLead, qualification: Qualification) -> str:
        payload = {
            "task": "score",
            "source": lead.source.value,
            "text": lead.message_text,
            "qualification": qualification.model_dump(),
        }
        return "<LEAD_JSON>\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n</LEAD_JSON>"


def load_pack(version: str = "v2", directory: Path | None = None) -> PromptPack:
    base = (directory or PROMPT_DIR) / version
    qualify_system = (base / "qualify.md").read_text(encoding="utf-8")
    score_system = (base / "score.md").read_text(encoding="utf-8")
    match = _RUBRIC_RE.search(score_system)
    if not match:
        raise ValueError(f"prompt pack {version} has no <RUBRIC_JSON> block in score.md")
    rubric = json.loads(match.group(1))
    rubric.setdefault("version", version)
    return PromptPack(
        version=version,
        qualify_system=qualify_system,
        score_system=score_system,
        rubric=rubric,
    )
