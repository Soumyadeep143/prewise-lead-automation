from __future__ import annotations

import dataclasses

import pytest

from leadflow.config import Settings
from leadflow.pipeline import Pipeline


def make_settings(**overrides) -> Settings:
    base = Settings(
        db_path=":memory:",
        provider="reference",
        prompt_version="v2",
        api_key="",
        delivery="simulated",
        hot_confidence=0.70,
        review_confidence=0.55,
        max_automated_messages=3,
        webhook_secret="test-secret",
    )
    return dataclasses.replace(base, **overrides)


@pytest.fixture()
def settings() -> Settings:
    return make_settings()


@pytest.fixture()
def pipeline(settings) -> Pipeline:
    return Pipeline.build(settings=settings)


@pytest.fixture()
def pipeline_v1(settings) -> Pipeline:
    return Pipeline.build(settings=dataclasses.replace(settings, prompt_version="v1"))


def website_payload(**fields) -> dict:
    payload = {
        "form_id": "contact",
        "event_id": fields.pop("event_id", "evt_1"),
        "fields": {
            "name": "Rahul Menon",
            "email": "rahul@brightline.example",
            "company": "Brightline Logistics",
            **fields,
        },
    }
    return payload


def instagram_dm(text: str, mid: str = "mid_1", handle: str = "ig_handle_1") -> dict:
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "17841400000000001",
                "time": 1765900000,
                "messaging": [
                    {
                        "sender": {"id": handle},
                        "timestamp": 1765900000123,
                        "message": {"mid": mid, "text": text},
                    }
                ],
            }
        ],
    }


def instagram_lead_form(leadgen_id: str = "lg_1", **fields) -> dict:
    field_data = [{"name": k, "values": [v]} for k, v in fields.items()]
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "17841400000000001",
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "leadgen_id": leadgen_id,
                            "created_time": 1765900000,
                            "form_id": "form_1",
                            "field_data": field_data,
                        },
                    }
                ],
            }
        ],
    }
