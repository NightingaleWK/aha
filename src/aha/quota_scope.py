"""Confirm which bound local sources represent this account's main weekly quota."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from . import time_ranges
from .domain import AppError, parse_date
from .source_bindings import CodexBinding, configured_codex_sources, deactivate_quota_source

if TYPE_CHECKING:
    import sqlite3

    from .storage import Store

_HISTORY_KEY = "quota_history_since"
_ATTEMPT_PREFIX = "quota_attempt_"
_SOURCE_NAMES = {"windows": "Windows Codex", "wsl": "WSL Codex"}
_SOURCE_ID = re.compile("[0-9a-f]{64}")


def _revision(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT value FROM settings WHERE key='quota_revision'"
    ).fetchone()
    return int(row[0]) if row is not None else 0


def _since_epoch(since: str | None) -> int:
    if since is None:
        return 0
    return max(0, time_ranges.midnight(parse_date(since)))


def _active(connection: sqlite3.Connection) -> dict[str, int]:
    return {
        row["source_id"]: row["since_at"]
        for row in connection.execute(
            "SELECT source_id,since_at FROM codex_quota_sources WHERE enabled=1"
        )
    }


def _history_since(connection: sqlite3.Connection) -> str | None:
    result = connection.execute(
        "SELECT value FROM settings WHERE key=?", (_HISTORY_KEY,)
    ).fetchone()
    return (str(result[0]) or None) if result is not None else None


def capture_sources(
    store: Store, bindings: dict[str, CodexBinding]
) -> dict[str, int]:
    with store.read_connection() as connection:
        active = _active(connection)
        return {
            binding.source_id: active[binding.source_id]
            for binding in bindings.values()
            if binding.source_id in active
        }


def _scope_payload(
    store: Store, connection: sqlite3.Connection, bindings: dict[str, CodexBinding]
) -> dict[str, Any]:
    active = _active(connection)
    sources = []
    for kind, binding in bindings.items():
        source_id = binding.source_id
        since_at = active.get(source_id)
        selected = since_at is not None
        since = (
            time_ranges.at_epoch(since_at).date().isoformat()
            if since_at else binding.since
        )
        payload: dict[str, Any] = {
            "id": source_id, "kind": kind, "label": _SOURCE_NAMES[kind],
            "selected": selected, "since": since,
        }
        last = connection.execute(
            "SELECT value FROM settings WHERE key=?", (_ATTEMPT_PREFIX + source_id,)
        ).fetchone()
        if selected and last is not None:
            attempt = store._decode(last[0])
            if isinstance(attempt, dict):
                payload["quota"] = attempt
        sources.append(payload)
    return {
        "required": not any(source["selected"] for source in sources),
        "since": _history_since(connection),
        "sources": sources,
        "revision": _revision(connection),
    }


def read_scope(store: Store, connection: sqlite3.Connection) -> dict[str, Any]:
    try:
        bindings = configured_codex_sources(store, connection)
    except AppError as error:
        if error.code not in {"source_binding_damaged", "device_identity_unavailable"}:
            raise
        return {**_scope_payload(store, connection, {}), "message": error.message}
    return _scope_payload(store, connection, bindings)


def set_scope(store: Store, body: dict[str, Any]) -> dict[str, Any]:
    from .quota_cycles import publish_cycles

    selected = body.get("source_ids")
    expected = body.get("expected_revision")
    since = body.get("since")
    if (
        set(body) - {"source_ids", "since", "expected_revision"}
        or not isinstance(selected, list)
        or not 1 <= len(selected) <= len(_SOURCE_NAMES)
        or any(not isinstance(value, str) or not _SOURCE_ID.fullmatch(value)
               for value in selected)
        or len(set(selected)) != len(selected)
        or type(expected) is not int
        or expected < 0
        or (since is not None and (not isinstance(since, str) or len(since) != 10))
    ):
        raise AppError("invalid_quota_scope", "请选择同属该账号的 Codex 来源和有效起始日。")
    since_at = _since_epoch(since)
    with store._transaction():
        connection = store._db
        bindings = configured_codex_sources(store, connection)
        bindings_by_id = {binding.source_id: binding for binding in bindings.values()}
        if any(source_id not in bindings_by_id for source_id in selected):
            raise AppError(
                "stale_quota_scope", "Codex 来源已更新，请重新确认额度来源。", 409
            )
        requested = {
            source_id: max(since_at, _since_epoch(bindings_by_id[source_id].since))
            for source_id in selected
        }
        current = _active(connection)
        if current == requested and _history_since(connection) == since:
            return _scope_payload(store, connection, bindings)
        if _revision(connection) != expected:
            raise AppError(
                "stale_quota_scope", "额度范围已更新，请重新打开来源设置。", 409
            )
        confirmed = store._now()
        until_at = time_ranges.epoch(time_ranges.current_time())
        for source_id in current.keys() - requested.keys():
            deactivate_quota_source(connection, source_id, until_at)
        source_range_changed = current.keys() != requested.keys()
        for source_id, lower_bound in requested.items():
            stored = connection.execute(
                "SELECT since_at FROM codex_quota_sources WHERE source_id=?", (source_id,)
            ).fetchone()
            if stored is not None and stored[0] != lower_bound:
                source_range_changed = True
                connection.execute(
                    "DELETE FROM codex_quota_file_progress WHERE source_id=?", (source_id,)
                )
                connection.execute(
                    "DELETE FROM settings WHERE key=?", (_ATTEMPT_PREFIX + source_id,)
                )
            connection.execute(
                """INSERT INTO codex_quota_sources(source_id,since_at,confirmed_at,enabled)
                   VALUES(?,?,?,1)
                   ON CONFLICT(source_id) DO UPDATE SET since_at=excluded.since_at,
                      confirmed_at=excluded.confirmed_at,enabled=1,until_at=NULL
                   WHERE since_at!=excluded.since_at OR enabled=0""",
                (source_id, lower_bound, confirmed),
            )
        if source_range_changed:
            publish_cycles(connection)
        connection.execute(
            """INSERT INTO settings(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (_HISTORY_KEY, since or ""),
        )
        connection.execute(
            "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='quota_revision'"
        )
        return _scope_payload(store, connection, bindings)


def record_attempt(store: Store, source_id: str, result: dict[str, Any]) -> None:
    with store._staging_transaction(lambda: None):
        store._db.execute(
            """INSERT INTO settings(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (_ATTEMPT_PREFIX + source_id, store._encode(result)),
        )
