"""Synthetic weekly quota history with a natural rollover and two early resets."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import zstandard

SESSION = "019aa0bf-0730-7000-8000-000000000039"
NATURAL_OLD = "2026-11-23T09:15:00+08:00"
NATURAL_DUE = "2026-11-30T09:15:00+08:00"
DIRECT_DUE = "2026-12-03T23:58:00+08:00"
CARD_DUE = "2026-12-07T09:15:00+08:00"
EDGE_RESPONSE = "2026-11-26T23:58:07+08:00"


def write_quota_rollout(root: Path, *, compressed: bool = False) -> Path:
    filename = f"rollout-2026-11-16T09-15-00-{SESSION}.jsonl"
    destination = root / ("archived_sessions" if compressed else "sessions") / filename
    if compressed:
        destination = destination.with_name(filename + ".zst")
    destination.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    count = 0
    single = {
        "input_tokens": 60, "cached_input_tokens": 20, "output_tokens": 15,
        "reasoning_output_tokens": 2, "total_tokens": 75,
    }

    def emit(stamp: str, kind: str, payload: dict[str, Any]) -> None:
        lines.append(json.dumps({"timestamp": stamp, "type": kind, "payload": payload}))

    def response(stamp: str, due: str | None, used: int = 0) -> None:
        nonlocal count
        count += 1
        turn = f"turn-{count}"
        model = "gpt-6.2-sol" if count % 2 else "gpt-6.1-sol"
        total = {key: value * count for key, value in single.items()}
        emit(stamp, "turn_context", {"turn_id": turn, "model": model})
        emit(stamp, "token_usage_record", {
            "thread_id": SESSION, "turn_id": turn, "response_id": f"response-{count}",
            "model": model, "usage": single, "thread_token_usage": total,
        })
        if due is not None:
            snapshot = (datetime.fromisoformat(stamp) + timedelta(milliseconds=20)).isoformat()
            emit(snapshot, "event_msg", {
                "type": "token_count",
                "info": {"last_token_usage": single, "total_token_usage": total},
                "rate_limits": {
                    "limit_id": "codex", "plan_type": "prolite",
                    "primary": {
                        "used_percent": used, "window_minutes": 10080,
                        "resets_at": int(datetime.fromisoformat(due).timestamp()),
                    },
                    "secondary": None, "credits": {"opaque": "quota-private-sentinel"},
                },
            })

    emit("2026-11-16T09:15:00+08:00", "session_meta", {"id": SESSION, "cwd": "C:/synthetic/cycles"})
    response("2026-11-16T09:15:02+08:00", NATURAL_OLD, 0)
    response("2026-11-23T09:14:55+08:00", NATURAL_OLD, 75)
    response("2026-11-23T09:15:01+08:00", NATURAL_DUE, 0)
    response("2026-11-23T09:15:10+08:00", NATURAL_DUE, 1)
    response("2026-11-25T10:00:00+08:00", NATURAL_DUE, 55)
    response("2026-11-26T23:57:52+08:00", NATURAL_DUE, 60)
    response(EDGE_RESPONSE, None)
    response("2026-11-26T23:58:26+08:00", DIRECT_DUE, 0)
    response("2026-11-26T23:58:40+08:00", DIRECT_DUE, 2)
    response("2026-11-29T18:25:00+08:00", DIRECT_DUE, 51)
    response("2026-11-30T09:14:58+08:00", DIRECT_DUE, 55)
    response("2026-11-30T09:15:06+08:00", CARD_DUE, 0)
    response("2026-11-30T09:16:00+08:00", CARD_DUE, 1)
    response("2026-12-01T08:00:00+08:00", CARD_DUE, 24)

    payload = ("\n".join(lines) + "\n").encode()
    if compressed:
        payload = zstandard.ZstdCompressor().compress(payload)
    destination.write_bytes(payload)
    return destination
