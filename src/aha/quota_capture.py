"""Publish the bounded quota projection from a confirmed native Codex source."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from time import monotonic
from typing import TYPE_CHECKING, Any

from .codex_sessions import (
    CodexSource,
    NativeQuota,
    NativeQuotaLink,
    NativeQuotaObservation,
    ScanPlan,
    _cancelled,
    scan_source,
)
from .domain import AppError, content_hash
from .sync import LOCAL_STAGING_TIMEOUT, _CombinedCancel

if TYPE_CHECKING:
    from .storage import Store

_STAGE_SCHEMA = """
CREATE TABLE observations(id TEXT PRIMARY KEY,observed_at_us INTEGER NOT NULL,
 resets_at INTEGER NOT NULL,used_bp INTEGER NOT NULL,plan_type TEXT);
CREATE TABLE links(observation_id TEXT NOT NULL,record_key TEXT NOT NULL,
 PRIMARY KEY(observation_id,record_key));
CREATE TABLE exclusions(record_key TEXT PRIMARY KEY);
CREATE TABLE cursors(path_key TEXT PRIMARY KEY,previous_json TEXT,next_json TEXT NOT NULL);
"""


def _confirmed_at(
    connection: sqlite3.Connection, source_id: str, since_at: int, expected: str | None = None,
) -> str:
    row = connection.execute(
        "SELECT confirmed_at FROM codex_quota_sources"
        " WHERE source_id=? AND enabled=1 AND since_at=?",
        (source_id, since_at),
    ).fetchone()
    if row is None or not isinstance(row[0], str) or (expected is not None and row[0] != expected):
        raise AppError("stale_quota_source", "周期统计的来源已变化，请重新确认后同步。", 409)
    return row[0]


def _cursor_json(connection: sqlite3.Connection, source_id: str, key: str) -> str | None:
    row = connection.execute(
        "SELECT cursor_json FROM codex_quota_file_progress WHERE source_id=? AND path_key=?",
        (source_id, key),
    ).fetchone()
    return str(row[0]) if row else None


def _publish(
    connection: sqlite3.Connection, stage: sqlite3.Connection, source_id: str,
    check: Callable[[], None],
) -> dict[str, int]:
    from .quota_cycles import publish_cycles

    for key, previous, cursor in stage.execute(
        "SELECT path_key,previous_json,next_json FROM cursors"
    ):
        check()
        if _cursor_json(connection, source_id, key) != previous:
            raise AppError("stale_quota_progress", "额度读取进度已更新，请重新同步。", 409)
        connection.execute("""
            INSERT INTO codex_quota_file_progress(source_id,path_key,cursor_json) VALUES(?,?,?)
            ON CONFLICT(source_id,path_key) DO UPDATE SET cursor_json=excluded.cursor_json
            WHERE cursor_json!=excluded.cursor_json
        """, (source_id, key, cursor))

    earliest: int | None = None
    observations = 0
    for row in stage.execute(
        "SELECT id,observed_at_us,resets_at,used_bp,plan_type FROM observations"
    ):
        check()
        connection.execute("""
            INSERT INTO codex_quota_observations(id,observed_at_us,resets_at,used_bp,plan_type)
            VALUES(?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, row)
        inserted = connection.execute("""
            INSERT INTO codex_quota_observation_sources(observation_id,source_id) VALUES(?,?)
            ON CONFLICT(observation_id,source_id) DO NOTHING
        """, (row[0], source_id)).rowcount
        if inserted:
            observations += 1
            earliest = row[1] if earliest is None else min(earliest, row[1])

    def scoped_rows(query: str) -> Iterator[tuple[Any, ...]]:
        for row in stage.execute(query):
            check()
            yield (*row, source_id)

    links = connection.executemany("""
        INSERT INTO codex_quota_record_links(observation_id,record_key,source_id) VALUES(?,?,?)
        ON CONFLICT(observation_id,record_key,source_id) DO NOTHING
    """, scoped_rows("SELECT observation_id,record_key FROM links")).rowcount
    exclusions = connection.executemany("""
        INSERT INTO codex_quota_record_exclusions(record_key,source_id) VALUES(?,?)
        ON CONFLICT(record_key,source_id) DO NOTHING
    """, scoped_rows("SELECT record_key FROM exclusions")).rowcount
    check()
    if earliest is not None:
        def interrupted() -> int:
            try:
                check()
            except AppError:
                return 1
            return 0

        # A late observation can require revisiting a large committed window.
        # The staging transaction rechecks cancellation after rolling back.
        connection.set_progress_handler(interrupted, 1000)
        try:
            publish_cycles(connection, affected_at_us=earliest)
        finally:
            connection.set_progress_handler(None, 0)
    if observations or links or exclusions:
        connection.execute(
            "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='quota_revision'"
        )
    revision = connection.execute(
        "SELECT value FROM settings WHERE key='quota_revision'"
    ).fetchone()
    return {
        "observations": observations, "links": links, "exclusions": exclusions,
        "quota_revision": int(revision[0]),
    }


def capture_quota(
    store: Store, source: CodexSource, source_id: str, since_at: int, *,
    cancel: threading.Event | None = None, plan: ScanPlan | None = None,
) -> dict[str, Any]:
    """Backfill or append a quota batch with its own cursor and coverage."""
    signal = _CombinedCancel(store._sync_cancel, cancel)
    _cancelled(signal)
    with closing(sqlite3.connect("")) as stage:
        stage.executescript(_STAGE_SCHEMA)
        events = 0

        def observe(evidence: NativeQuota) -> None:
            nonlocal events
            if isinstance(evidence, NativeQuotaObservation):
                events += 1
                stage.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)", (
                    evidence.id, evidence.observed_at_us, evidence.resets_at,
                    evidence.used_bp, evidence.plan_type,
                ))
            elif isinstance(evidence, NativeQuotaLink):
                stage.execute("INSERT OR IGNORE INTO links VALUES(?,?)",
                              (evidence.observation_id, evidence.record_key))
            else:
                stage.execute("INSERT OR IGNORE INTO exclusions VALUES(?)", (evidence.record_key,))

        with store.read_connection() as reader:
            confirmation = _confirmed_at(reader, source_id, since_at)

            def cursor_key(path: str) -> str:
                return content_hash(["codex-quota-cursor-v1", since_at, path])

            def load_cursor(path: str) -> dict[str, Any] | None:
                raw = _cursor_json(reader, source_id, cursor_key(path))
                if raw is None:
                    return None
                decoded = store._decode(raw)
                if not isinstance(decoded, dict):
                    raise AppError("storage_damaged", "额度读取进度无法读取。", 409)
                return decoded

            def remember_cursor(path: str, cursor: dict[str, Any]) -> None:
                key = cursor_key(path)
                previous = _cursor_json(reader, source_id, key)
                stage.execute(
                    "INSERT INTO cursors VALUES(?,?,?)", (key, previous, store._encode(cursor))
                )

            result = scan_source(
                source, load_cursor, None, remember_cursor, cancel=signal, plan=plan,
                on_quota=observe, quota_since_at=since_at,
            )

        deadline = monotonic() + LOCAL_STAGING_TIMEOUT

        def check() -> None:
            _cancelled(signal)
            if monotonic() >= deadline:
                raise AppError("quota_publish_timeout", "额度资料保存超时，请重新同步。", 409)

        with store._staging_transaction(check, deadline):
            connection = store._db
            _confirmed_at(connection, source_id, since_at, confirmation)
            published = _publish(connection, stage, source_id, check)
        return {**result, **published, "events": events}
