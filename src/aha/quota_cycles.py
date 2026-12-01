"""Account-week observations, their stable cycle projection and ledger membership."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import time_ranges
from .domain import BEIJING, AppError, canonical_bytes, content_hash

if TYPE_CHECKING:
    from .storage import Store

SECOND = 1_000_000
WEEK = 7 * 86400
ANCHOR_JITTER = 60
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MAX_EPOCH_SECOND = time_ranges.epoch(datetime.max.replace(tzinfo=BEIJING, microsecond=0))
KINDS = frozenset({"natural", "card", "direct", "unknown"})
MANUAL_KINDS = KINDS - {"unknown"}
MAX_TREND_POINTS = 84


@dataclass(frozen=True, slots=True)
class _Observation:
    id: str
    at: int
    due: int
    used: int
    previous_cycle_id: str | None


@dataclass(slots=True)
class _Window:
    anchor: int
    samples: list[_Observation]
    start_low: int | None
    start_high: int
    natural: bool = False
    partial: bool = False
    end_low: int | None = None
    end_high: int | None = None

    @property
    def first(self) -> _Observation:
        return self.samples[0]

    @property
    def last(self) -> _Observation:
        return self.samples[-1]


@dataclass(slots=True)
class _Candidate:
    first: _Observation
    natural: bool
    interleaved: list[_Observation] = field(default_factory=list)


def _timestamp_us(value: str) -> int:
    span = datetime.fromisoformat(value) - EPOCH
    return (span.days * 86400 + span.seconds) * SECOND + span.microseconds


def _iso(value: int | None) -> str | None:
    if value is None:
        return None
    stamp = (EPOCH + timedelta(microseconds=value)).astimezone(BEIJING)
    return stamp.isoformat(timespec="microseconds" if stamp.microsecond else "seconds")


def _same_anchor(left: int, right: int) -> bool:
    return abs(left - right) <= ANCHOR_JITTER


def _plausible(observation: _Observation) -> bool:
    # A cached old estimate can outlive its deadline. A new seven-day anchor
    # should also be near or past the observed start, allowing clock/rounding drift.
    offset = observation.due * SECOND - observation.at
    return -ANCHOR_JITTER * SECOND < offset <= (WEEK + ANCHOR_JITTER) * SECOND


def _transition(window: _Window, first: _Observation) -> _Candidate | None:
    old = window.last
    if first.at <= old.at:
        return None
    previous_due = old.due * SECOND
    estimated_start = (first.due - WEEK) * SECOND
    expired = (
        old.at < previous_due <= first.at and old.due != first.due
        and estimated_start >= previous_due - ANCHOR_JITTER * SECOND
    )
    restored = (
        first.used < old.used
        and old.at - ANCHOR_JITTER * SECOND < estimated_start <= first.at + ANCHOR_JITTER * SECOND
        and first.due != old.due
        and (
            not _same_anchor(window.anchor, first.due)
            # Within the display-jitter range a fresh, full window needs the
            # additional chronological signal of a new projected start.
            or (first.used == 0 and old.at < estimated_start <= first.at)
        )
    )
    natural = expired and first.at - old.at < WEEK * SECOND
    return _Candidate(first, natural) if expired or restored else None


def _close_window(
    window: _Window, candidate: _Candidate
) -> tuple[int | None, int, bool]:
    first = candidate.first
    previous = window.last
    if first.at - previous.at >= WEEK * SECOND:
        # The gap can contain more than this transition. Keep observations on
        # each side without assigning the entire empty range to either cycle.
        window.end_low = previous.at + 1
        window.partial = True
        return None, first.at, False
    exact_natural = (
        candidate.natural
        and first.at == previous.due * SECOND == (first.due - WEEK) * SECOND
        and previous.at >= first.at - SECOND
        and window.anchor == previous.due
    )
    low = first.at if exact_natural else previous.at + 1
    window.end_low = low
    window.end_high = first.at
    natural = candidate.natural
    # The planned deadline is a useful inference when tightly bracketed. A
    # long idle interval can also hide an ordinary or a promotional refresh.
    natural = natural and first.at - previous.at <= 86400 * SECOND
    return low, first.at, natural


def _windows(
    observations: Iterable[_Observation], seed: sqlite3.Row | None,
) -> Iterator[_Window]:
    current: _Window | None = None
    candidate: _Candidate | None = None
    for point in observations:
        if not _plausible(point):
            if current is not None:
                current.partial = True
            continue
        if current is None:
            if seed is not None and point.id == seed["first_observation_id"]:
                current = _Window(
                    seed["anchor_at"], [point], seed["start_earliest_us"],
                    seed["start_latest_us"], bool(seed["natural"]),
                )
            else:
                current = _Window(point.due, [point], None, point.at)
            continue

        if (
            candidate is not None and _same_anchor(candidate.first.due, point.due)
            and point.at > candidate.first.at
            and point.used >= candidate.first.used
            and (
                not _same_anchor(current.anchor, point.due)
                or point.due == candidate.first.due
            )
        ):
            low, high, natural = _close_window(current, candidate)
            next_window = _Window(
                candidate.first.due, [candidate.first, point], low, high, natural,
            )
            yield current
            current, candidate = next_window, None
            continue

        inferred = _transition(current, point)
        if _same_anchor(current.anchor, point.due) and inferred is None:
            # Multiple active threads can report one late old observation
            # between two new-window observations. Defer it within the same
            # tolerance, then either discard it or recover the old sequence.
            if candidate is not None:
                if (
                    point.at - candidate.first.at <= ANCHOR_JITTER * SECOND
                    or point.used <= current.last.used
                ):
                    candidate.interleaved.append(point)
                    continue
                current.samples.extend(candidate.interleaved)
                candidate = None
            current.samples.append(point)
            continue

        if candidate is not None and candidate.first.at == point.at:
            continue
        if candidate is not None:
            current.samples.extend(candidate.interleaved)
            inferred = _transition(current, point)
        if inferred is not None:
            candidate = inferred
        else:
            candidate = None
            current.partial = True
    if current is not None:
        if candidate is not None:
            current.samples.extend(candidate.interleaved)
            current.partial = True
        yield current


def _projection_seed(
    previous: list[sqlite3.Row], affected_at_us: int | None,
) -> sqlite3.Row | None:
    if affected_at_us is None:
        return None
    visible = [row for row in previous if row["visible"]]
    applicable = [
        i for i, row in enumerate(visible) if row["first_observed_at_us"] <= affected_at_us
    ]
    if applicable and applicable[-1] >= 2:
        # Revisit the prior cycle too, including both sides of a late boundary.
        return visible[applicable[-1] - 1]
    return None


def _window_identity(
    window: _Window, existing: dict[str, sqlite3.Row], chosen: set[str],
) -> tuple[str, str, bool]:
    candidates = {
        sample.previous_cycle_id for sample in window.samples if sample.previous_cycle_id
    }
    if not candidates:
        # Re-enabling an older covered interval can restore its hidden cycle
        # and manual reason even after the visible sample projection was pruned.
        candidates = {
            identity for identity, row in existing.items()
            if _same_anchor(row["anchor_at"], window.anchor)
            and row["first_observed_at_us"] <= window.last.at
            and row["last_observed_at_us"] >= window.first.at
            and not row["visible"]
        }
    if len(candidates) == 1:
        identity = next(iter(candidates))
        if identity not in chosen:
            return identity, str(existing[identity]["identity_observation_id"]), False
    conflict = bool(candidates)
    identity = content_hash(["codex-quota-cycle", window.first.id])
    if conflict:
        identity = content_hash(["codex-quota-cycle-conflict", window.first.id, sorted(candidates)])
    return identity, window.first.id, conflict


def publish_cycles(connection: sqlite3.Connection, affected_at_us: int | None = None) -> None:
    """Publish the current cycle projection inside the capture or scope transaction."""
    previous = list(connection.execute(
        "SELECT * FROM codex_quota_cycles ORDER BY first_observed_at_us,id"
    ))
    seed = _projection_seed(previous, affected_at_us)
    floor = int(seed["first_observed_at_us"]) if seed is not None else 0
    existing = {str(row["id"]): row for row in previous}
    observations = connection.execute("""SELECT o.id,o.observed_at_us,o.resets_at,o.used_bp,
        m.cycle_id FROM codex_quota_observations o
        LEFT JOIN codex_quota_cycle_samples m ON m.observation_id=o.id
        WHERE o.observed_at_us>=? AND EXISTS(
            SELECT 1 FROM codex_quota_observation_sources os
            JOIN codex_quota_sources s ON s.source_id=os.source_id
            WHERE os.observation_id=o.id AND s.since_at<=o.observed_at_us/1000000
              AND (s.until_at IS NULL OR o.observed_at_us/1000000<s.until_at)
        ) ORDER BY o.observed_at_us,o.id""", (floor,))
    connection.execute("""CREATE TEMP TABLE quota_sample_projection(
        observation_id TEXT PRIMARY KEY,cycle_id TEXT NOT NULL
    )""")
    connection.execute(
        "CREATE INDEX temp.quota_projection_cycle ON quota_sample_projection(cycle_id)"
    )
    chosen: set[str] = set()
    try:
        for window in _windows((_Observation(*row) for row in observations), seed):
            identity, identity_observation, conflict = _window_identity(window, existing, chosen)
            chosen.add(identity)
            connection.execute("""INSERT INTO codex_quota_cycles
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)
                ON CONFLICT(id) DO UPDATE SET anchor_at=excluded.anchor_at,
                scheduled_at=excluded.scheduled_at,first_observation_id=excluded.first_observation_id,
                last_observation_id=excluded.last_observation_id,
                first_observed_at_us=excluded.first_observed_at_us,
                last_observed_at_us=excluded.last_observed_at_us,
                start_earliest_us=excluded.start_earliest_us,start_latest_us=excluded.start_latest_us,
                end_earliest_us=excluded.end_earliest_us,end_latest_us=excluded.end_latest_us,
                natural=excluded.natural,partial=excluded.partial,visible=1""",
                (
                    identity, window.anchor, window.last.due, identity_observation, window.first.id,
                    window.last.id, window.first.at, window.last.at, window.start_low,
                    window.start_high, window.end_low, window.end_high,
                    int(window.natural and not conflict), int(window.partial or conflict),
                ),
            )
            connection.executemany("INSERT INTO temp.quota_sample_projection VALUES(?,?)", (
                (sample.id, identity) for sample in window.samples
            ))
        connection.execute("""UPDATE codex_quota_cycles SET visible=0
            WHERE visible=1 AND first_observed_at_us>=? AND NOT EXISTS(
                SELECT 1 FROM temp.quota_sample_projection p WHERE p.cycle_id=codex_quota_cycles.id
            )""", (floor,))
        connection.execute("""DELETE FROM codex_quota_cycle_samples WHERE observation_id IN (
            SELECT o.id FROM codex_quota_observations o WHERE o.observed_at_us>=? AND NOT EXISTS(
                SELECT 1 FROM temp.quota_sample_projection p WHERE p.observation_id=o.id
            )
        )""", (floor,))
        connection.execute("""INSERT INTO codex_quota_cycle_samples
            SELECT observation_id,cycle_id FROM temp.quota_sample_projection WHERE 1
            ON CONFLICT(observation_id) DO UPDATE SET cycle_id=excluded.cycle_id
            WHERE excluded.cycle_id!=codex_quota_cycle_samples.cycle_id""")
    finally:
        observations.close()
        connection.execute("DROP TABLE temp.quota_sample_projection")


_CYCLE_SELECT = """SELECT c.*,o.used_bp,e.kind AS manual_kind,e.confirmed_at
    FROM codex_quota_cycles c
    JOIN codex_quota_observations o ON o.id=c.last_observation_id
    LEFT JOIN codex_quota_reason_events e ON e.id=(
        SELECT r.id FROM codex_quota_reason_events r
        WHERE r.cycle_id=c.id ORDER BY r.id DESC LIMIT 1
    ) WHERE c.visible=1"""
_KIND_SQL = "COALESCE(e.kind,CASE WHEN c.natural=1 THEN 'natural' ELSE 'unknown' END)"


@dataclass(frozen=True, slots=True)
class _Limits:
    low: int
    high: int
    definite_low: int
    definite_high: int


def _limits(cycle: sqlite3.Row, as_of: int) -> _Limits:
    until = (as_of + 1) * SECOND
    low = cycle["start_earliest_us"]
    started = cycle["start_latest_us"]
    if low is None:
        low = started
    close_low, close_high = cycle["end_earliest_us"], cycle["end_latest_us"]
    if close_low is None:
        last = cycle["last_observed_at_us"] + 1
        return _Limits(
            low, min(until, max(last, cycle["scheduled_at"] * SECOND)),
            started, min(until, last),
        )
    return _Limits(low, min(until, close_high or close_low), started, min(until, close_low))


def _cycle_row(connection: sqlite3.Connection, cycle_id: str) -> sqlite3.Row:
    result: sqlite3.Row | None = connection.execute(
        _CYCLE_SELECT + " AND c.id=?", (cycle_id,)
    ).fetchone()
    if result is None:
        raise AppError("quota_cycle_not_found", "找不到这个额度周期，请刷新周期列表。", 404)
    return result


def _quota_revision(connection: sqlite3.Connection) -> int:
    value = connection.execute("SELECT value FROM settings WHERE key='quota_revision'").fetchone()
    return int(value[0])


def _captured_second() -> int:
    return time_ranges.epoch(time_ranges.current_time())


def _as_of(value: str) -> int:
    try:
        if len(value) != 25:
            raise ValueError
        result = _timestamp_us(value) // SECOND
        if result < 0 or _iso(result * SECOND) != value:
            raise ValueError
        return result
    except (ValueError, TypeError, OverflowError) as exc:
        raise AppError("invalid_quota_filter", "周期统计的截至时间无效。") from exc


def _selection(
    store: Store, connection: sqlite3.Connection, as_of: int, *parameters: str,
) -> str:
    return content_hash([
        "quota-cycle-view", as_of, *parameters, _quota_revision(connection),
        store.revisions(connection),
    ])


def _stale_query() -> AppError:
    return AppError("stale_quota_query", "周期统计资料已变化，请刷新当前周期。", 409)


def _encode_cursor(
    selection: str, as_of: int, time: int, key: str, previous: bool = False,
) -> str:
    return base64.urlsafe_b64encode(
        canonical_bytes([selection, as_of, time, key, previous])
    ).decode("ascii")


@dataclass(frozen=True, slots=True)
class _Cursor:
    selection: str
    as_of: int
    time: int
    key: str
    previous: bool


def _decode_cursor(cursor: str | None) -> _Cursor | None:
    if cursor is None:
        return None
    try:
        if len(cursor) > 1024:
            raise ValueError
        data = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if (
            not isinstance(data, list) or len(data) != 5
            or not isinstance(data[0], str) or len(data[0]) != 64
            or type(data[1]) is not int or not 0 <= data[1] <= MAX_EPOCH_SECOND
            or type(data[2]) is not int or not 0 <= data[2] < (MAX_EPOCH_SECOND + 1) * SECOND
            or not isinstance(data[3], str) or not 1 <= len(data[3]) <= 128
            or type(data[4]) is not bool
        ):
            raise ValueError
        return _Cursor(*data)
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise _stale_query() from exc


def _size(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise AppError("invalid_quota_filter", "周期统计的分页大小无效。")
    return value


def _filters(connection: sqlite3.Connection, project_id: str, model: str) -> None:
    for item in (project_id, model):
        if not isinstance(item, str) or not item or len(item) > 4096 or "\x00" in item:
            raise AppError("invalid_quota_filter", "周期统计的筛选条件无效。")
    if project_id not in {"all", "unassigned"} and connection.execute(
        "SELECT 1 FROM projects WHERE id=?", (project_id,)
    ).fetchone() is None:
        raise AppError("invalid_project", "所选项目不存在，请刷新。")


# Eligibility comes from a verified native source or a validated response pair.
# Drive the evidence joins from the materialized cycle candidates. Otherwise
# SQLite can scan the entire ledger and build temporary indexes for one period.
# Group every evidence path by authoritative record_key.
_MEMBERS = """
WITH RECURSIVE paired_keys(record_key) AS (
    SELECT l.record_key FROM codex_quota_cycle_samples m
    JOIN codex_quota_record_links l ON l.observation_id=m.observation_id
    JOIN codex_quota_sources s ON s.source_id=l.source_id
    JOIN codex_quota_observation_sources os
      ON os.observation_id=l.observation_id AND os.source_id=l.source_id
    JOIN codex_quota_observations o ON o.id=l.observation_id
    WHERE m.cycle_id=:cycle AND o.observed_at_us<:until
      AND s.since_at<=o.observed_at_us/1000000
      AND (s.until_at IS NULL OR o.observed_at_us/1000000<s.until_at)
    UNION SELECT a.canonical_key FROM paired_keys k
        JOIN record_aliases a ON a.alias_key=k.record_key
),
candidate AS MATERIALIZED (
    SELECT r.* FROM usage_records r
    WHERE {record_filter} AND r.event_time>=:first_second AND r.event_time<:last_second
    UNION ALL
    SELECT r.* FROM paired_keys k CROSS JOIN usage_records r ON r.record_key=k.record_key
    WHERE {record_filter} AND (r.event_time<:first_second OR r.event_time>=:last_second)
),
identities(record_key,evidence_key) AS (
    SELECT r.record_key,r.record_key FROM candidate r
    UNION SELECT r.record_key,v.record_key FROM candidate r
        CROSS JOIN usage_versions v ON v.id=r.version_id
    UNION SELECT k.record_key,a.alias_key FROM identities k
        JOIN record_aliases a ON a.canonical_key=k.evidence_key
),
sources(record_key,source_id) AS (
    SELECT k.record_key,e.source_id FROM identities k
    CROSS JOIN usage_records v ON v.record_key=k.evidence_key
    CROSS JOIN record_evidence e ON e.version_id=v.version_id
    CROSS JOIN codex_quota_sources s ON s.source_id=e.source_id
    CROSS JOIN source_profiles p ON p.id=s.source_id AND p.kind IN ('codex_windows','codex_wsl')
    CROSS JOIN candidate r ON r.record_key=k.record_key AND s.since_at<=r.event_time
      AND (s.until_at IS NULL OR r.event_time<s.until_at)
),
links(record_key,source_id,cycle_id) AS MATERIALIZED (
    SELECT k.record_key,l.source_id,m.cycle_id FROM identities k
    CROSS JOIN codex_quota_record_links l ON l.record_key=k.evidence_key
    CROSS JOIN codex_quota_sources s ON s.source_id=l.source_id
    CROSS JOIN codex_quota_observation_sources os
      ON os.observation_id=l.observation_id AND os.source_id=l.source_id
    CROSS JOIN codex_quota_observations o ON o.id=l.observation_id
    CROSS JOIN codex_quota_cycle_samples m ON m.observation_id=l.observation_id
    CROSS JOIN candidate r ON r.record_key=k.record_key
    WHERE s.since_at<=r.event_time AND s.since_at<=o.observed_at_us/1000000
      AND (s.until_at IS NULL OR (r.event_time<s.until_at AND o.observed_at_us/1000000<s.until_at))
      AND o.observed_at_us<:until
),
source_names AS (
    SELECT s.record_key,MAX(p.kind='codex_windows') AS on_windows,
        MAX(p.kind='codex_wsl') AS on_wsl
    FROM (SELECT record_key,source_id FROM sources
          UNION SELECT record_key,source_id FROM links) s
    LEFT JOIN source_profiles p ON p.id=s.source_id
    GROUP BY s.record_key
),
pair_cycles AS (
    SELECT record_key,COUNT(DISTINCT cycle_id) AS link_count,
        MIN(cycle_id) AS linked_cycle,GROUP_CONCAT(DISTINCT cycle_id) AS paired_ids,
        MAX(cycle_id=:cycle) AS linked_here
    FROM links GROUP BY record_key
),
excluded AS (
    SELECT DISTINCT k.record_key FROM identities k
    JOIN codex_quota_record_exclusions x ON x.record_key=k.evidence_key
    JOIN codex_quota_sources s ON s.source_id=x.source_id
    JOIN candidate r ON r.record_key=k.record_key AND s.since_at<=r.event_time
      AND (s.until_at IS NULL OR r.event_time<s.until_at)
),
timestamps AS (
    SELECT r.record_key,r.event_time,json_extract(e.evidence_json,'$.timestamp') AS iso
    FROM candidate r JOIN codex_event_evidence e ON e.version_id=r.version_id
    WHERE (r.event_time IN (:lower_second,:upper_second,:definite_first,:definite_last)
           OR r.event_time<:first_second OR r.event_time>=:last_second)
      AND json_extract(e.evidence_json,'$.pending_reason') IS NULL
),
precise AS (
    SELECT record_key,CASE WHEN MIN(iso)=MAX(iso)
        THEN event_time*1000000+CAST(SUBSTR(MIN(iso),21,6) AS INTEGER) END AS observed
    FROM timestamps WHERE LENGTH(iso)=32 AND SUBSTR(iso,27)='+00:00'
      AND unixepoch(SUBSTR(iso,1,19))=event_time GROUP BY record_key
),
ranges AS (
    SELECT r.*,n.on_windows,n.on_wsl,l.paired_ids,l.linked_cycle,l.linked_here,
        COALESCE(l.link_count,0) AS link_count, x.record_key IS NOT NULL AS conflicts,
        COALESCE(p.observed,r.event_time*1000000) AS time_low,
        COALESCE(p.observed,(r.event_time+1)*1000000-1) AS time_high
    FROM candidate r JOIN source_names n ON n.record_key=r.record_key
    LEFT JOIN pair_cycles l ON l.record_key=r.record_key
    LEFT JOIN precise p ON p.record_key=r.record_key
    LEFT JOIN excluded x ON x.record_key=r.record_key
    WHERE x.record_key IS NULL OR l.link_count>0
),
members AS (
    SELECT r.*,CASE WHEN r.time_low>=:definite_low AND r.time_high<:definite_high
        AND r.conflicts=0 AND (r.link_count=0 OR (r.link_count=1 AND r.linked_cycle=:cycle))
        THEN CASE WHEN r.link_count=1 THEN 'snapshot' ELSE 'time' END
        ELSE 'pending' END AS basis
    FROM ranges r WHERE (r.time_high>=:low AND r.time_low<:high) OR r.linked_here
)
"""


def _members(
    cycle: sqlite3.Row, as_of: int, project_id: str = "all", model: str = "all",
    cursor: _Cursor | None = None,
) -> tuple[str, dict[str, Any]]:
    limits = _limits(cycle, as_of)
    first_second = limits.low // SECOND
    last_second = (limits.high + SECOND - 1) // SECOND
    predicates = [
        "r.kind='detail'", "r.suppressed=0", "r.availability_state IN ('available','claimed')",
        "r.event_time<:as_of_end",
    ]
    params: dict[str, Any] = {
        "first_second": first_second, "last_second": last_second,
        "low": limits.low, "high": limits.high, "definite_low": limits.definite_low,
        "definite_high": limits.definite_high, "cycle": cycle["id"],
        "until": (as_of + 1) * SECOND,
        "as_of_end": as_of + 1,
        "lower_second": limits.low // SECOND,
        "upper_second": limits.high // SECOND,
        "definite_first": limits.definite_low // SECOND,
        "definite_last": limits.definite_high // SECOND,
    }
    if project_id != "all":
        predicates.append("r.project_id=:project")
        params["project"] = "" if project_id == "unassigned" else project_id
    if model != "all":
        predicates.append("r.model=:model")
        params["model"] = model
    if cursor is not None:
        comparator = ">" if cursor.previous else "<"
        predicates.append(f"(r.event_time,r.record_key){comparator}(:seek_time,:seek_key)")
        params.update(seek_time=cursor.time, seek_key=cursor.key)
        if cursor.previous:
            params["first_second"] = max(first_second, cursor.time)
        else:
            params["last_second"] = min(last_second, cursor.time + 1)
    return _MEMBERS.format(record_filter=" AND ".join(predicates)), params


def _totals(connection: sqlite3.Connection, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    row = connection.execute(sql + """SELECT
        COUNT(*) FILTER (WHERE basis!='pending') AS record_count,
        COALESCE(integer_sum(request_count) FILTER (WHERE basis!='pending'),'0') AS request_count,
        COALESCE(integer_sum(total_tokens) FILTER (WHERE basis!='pending'),'0') AS total_tokens,
        COUNT(*) FILTER (WHERE basis='pending') AS pending_count
        FROM members""", params).fetchone()
    return dict(row)


def _cycle_descriptor(cycle: sqlite3.Row, as_of: int) -> dict[str, Any]:
    kind = cycle["manual_kind"] or ("natural" if cycle["natural"] else "unknown")
    start_low, start_high = cycle["start_earliest_us"], cycle["start_latest_us"]
    end_low, end_high = cycle["end_earliest_us"], cycle["end_latest_us"]
    scheduled = cycle["scheduled_at"] * SECOND
    if end_low is not None:
        status = "early" if end_high is not None and end_high < scheduled else "ended"
    else:
        status = "awaiting" if as_of >= cycle["scheduled_at"] else "active"
    end = {"earliest": _iso(end_low), "latest": _iso(end_high)} if end_low is not None else None
    return {
        "id": cycle["id"],
        "kind": kind,
        "status": status,
        "start": {"earliest": _iso(start_low), "latest": _iso(start_high)},
        "end": end,
    }


def _cycle_summary(
    cycle: sqlite3.Row, as_of: int, totals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    descriptor = _cycle_descriptor(cycle, as_of)
    start_low, start_high = cycle["start_earliest_us"], cycle["start_latest_us"]
    end_low, end_high = cycle["end_earliest_us"], cycle["end_latest_us"]
    scheduled = cycle["scheduled_at"] * SECOND
    if start_low is None or end_low is not None and end_high is None:
        duration = None
    else:
        endpoint = end_high if end_low is not None else min(as_of * SECOND, scheduled)
        duration = max(0, (endpoint - start_high) // SECOND)
    kind_basis = "user" if cycle["manual_kind"] else ("inferred" if cycle["natural"] else "unknown")
    summary: dict[str, Any] = {
        **descriptor,
        "kind_basis": kind_basis,
        "scheduled_at": _iso(scheduled),
        "as_of": _iso(as_of * SECOND),
        "quota": {
            "used_percent": cycle["used_bp"] / 100,
            "observed_at": _iso(cycle["last_observed_at_us"]),
        },
        "duration_seconds": duration,
    }
    if totals is None:
        return summary
    return {
        **summary,
        "record_count": totals["record_count"],
        "total_tokens": totals["total_tokens"],
        "pending_count": totals["pending_count"],
        "coverage": (
            "partial"
            if cycle["partial"] or start_low != start_high or end_low != end_high
            or totals["pending_count"] or descriptor["status"] == "awaiting"
            else "confirmed"
        ),
    }


def _validate_kind(kind: str) -> None:
    if kind != "all" and kind not in KINDS:
        raise AppError("invalid_quota_filter", "未知的周期开启方式。")


def list_cycles(
    store: Store, *, kind: str = "all", cursor: str | None = None, size: int = 20,
    include_summary: bool = True, connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    size = _size(size)
    _validate_kind(kind)
    position = _decode_cursor(cursor)
    as_of = position.as_of if position is not None else _captured_second()
    with (store.read_connection() if connection is None else nullcontext(connection)) as db:
        selection = _selection(store, db, as_of, "list", kind)
        terms = ["c.first_observed_at_us<?"]
        parameters: list[Any] = [(as_of + 1) * SECOND]
        if kind != "all":
            terms.append(_KIND_SQL + "=?")
            parameters.append(kind)
        if position is not None:
            if position.selection != selection or position.previous:
                raise _stale_query()
            terms.append("(c.first_observed_at_us,c.id)<(?,?)")
            parameters[0] = min(parameters[0], position.time + 1)
            parameters.extend([position.time, position.key])
        rows = db.execute(
            _CYCLE_SELECT + " AND " + " AND ".join(terms)
            + " ORDER BY c.first_observed_at_us DESC,c.id DESC LIMIT ?",
            [*parameters, size + 1],
        ).fetchall()
        current = db.execute("""SELECT id FROM codex_quota_cycles
            WHERE visible=1 AND first_observed_at_us<?
            ORDER BY first_observed_at_us DESC,id DESC LIMIT 1""",
            ((as_of + 1) * SECOND,),
        ).fetchone()
        next_cursor = None
        if len(rows) > size:
            rows.pop()
            tail = rows[-1]
            next_cursor = _encode_cursor(selection, as_of, tail["first_observed_at_us"], tail["id"])
        return {
            "cycles": [
                _cycle_summary(
                    cycle, as_of, _totals(db, *_members(cycle, as_of)) if include_summary else None,
                )
                for cycle in rows
            ],
            "current_cycle_id": current[0] if current is not None else None,
            "next_cursor": next_cursor,
            "quota_revision": _quota_revision(db),
            "as_of": _iso(as_of * SECOND),
            "revision": selection,
        }


def compare_cycles(
    store: Store, *, kind: str, cycle_ids: list[str], as_of: str, revision: str,
) -> dict[str, Any]:
    _validate_kind(kind)
    if not 1 <= len(cycle_ids) <= 24 or len(cycle_ids) != len(set(cycle_ids)):
        raise AppError("invalid_quota_filter", "请选择 1 至 24 个不同的额度周期进行对比。")
    captured = _as_of(as_of)
    with store.read_connection() as db:
        if revision != _selection(store, db, captured, "list", kind):
            raise _stale_query()
        placeholders = ",".join("?" for _ in cycle_ids)
        sql = _CYCLE_SELECT + f" AND c.id IN ({placeholders}) AND c.first_observed_at_us<?"
        parameters: list[Any] = [*cycle_ids, (captured + 1) * SECOND]
        if kind != "all":
            sql += " AND " + _KIND_SQL + "=?"
            parameters.append(kind)
        rows = {cycle["id"]: cycle for cycle in db.execute(sql, parameters)}
        if len(rows) != len(cycle_ids):
            raise _stale_query()
        return {
            "cycles": [
                _cycle_summary(cycle, captured, _totals(db, *_members(cycle, captured)))
                for cycle in (rows[cycle_id] for cycle_id in cycle_ids)
            ],
        }


@dataclass(slots=True)
class _Aggregate:
    records: int = 0
    tokens: int = 0
    requests: int = 0
    pending: int = 0
    last_at: int = 0

    def add(self, row: sqlite3.Row) -> None:
        if row["waiting"]:
            self.pending += row["records"]
        else:
            self.records += row["records"]
            self.tokens += int(row["tokens"])
            self.requests += int(row["requests"])
            self.last_at = max(self.last_at, row["time"])

    def summary(self) -> dict[str, Any]:
        return {
            "record_count": self.records,
            "total_tokens": str(self.tokens),
            "request_count": str(self.requests),
            "pending_count": self.pending,
        }


def _detail_statistics(
    db: sqlite3.Connection, cycle: sqlite3.Row, as_of: int, project_id: str, model: str,
) -> dict[str, Any]:
    # Resolve the authoritative membership once for all selections in this view.
    # SQLite returns exact bounded trend bins instead of individual usage rows.
    sql, params = _members(cycle, as_of)
    limits = _limits(cycle, as_of)
    begin = limits.low // SECOND
    duration = max(1, (limits.high + SECOND - 1) // SECOND - begin)
    width = (duration + MAX_TREND_POINTS - 1) // MAX_TREND_POINTS
    rows = db.execute(sql + """SELECT
        m.project_id,p.name,m.model,m.basis='pending' AS waiting,
        (m.event_time-:begin)/:width AS bucket,MAX(m.event_time) AS time,
        COUNT(*) AS records,integer_sum(m.total_tokens) AS tokens,
        integer_sum(m.request_count) AS requests
        FROM members m LEFT JOIN projects p ON p.id=m.project_id
        GROUP BY m.project_id,p.name,m.model,waiting,bucket""",
        {**params, "begin": begin, "width": width},
    )
    original, selected = _Aggregate(), _Aggregate()
    names: dict[str, str] = {}
    models: set[str] = set()
    projects: dict[str, _Aggregate] = {}
    buckets: dict[int, _Aggregate] = {}
    for row in rows:
        identity = row["project_id"] or "unassigned"
        names[identity] = row["name"] or "未归属"
        models.add(row["model"])
        original.add(row)
        if model not in ("all", row["model"]):
            continue
        if not row["waiting"]:
            projects.setdefault(identity, _Aggregate()).add(row)
        if project_id in ("all", identity):
            selected.add(row)
            if not row["waiting"]:
                buckets.setdefault(row["bucket"], _Aggregate()).add(row)

    total_tokens = total_requests = 0
    trend = []
    for _, totals in sorted(buckets.items()):
        total_tokens += totals.tokens
        total_requests += totals.requests
        trend.append({
            "time": _iso(totals.last_at * SECOND), "total_tokens": str(total_tokens),
            "request_count": str(total_requests),
        })
    return {
        "original": original.summary(),
        "summary": selected.summary(),
        "options": {
            "projects": [
                {"id": identity, "name": names[identity]}
                for identity in sorted(names, key=lambda key: (
                    key == "unassigned", names[key], key,
                ))
            ],
            "models": sorted(models),
        },
        "projects": [
            {
                "id": identity, "name": names[identity], "total_tokens": str(totals.tokens),
                "record_count": totals.records,
            }
            for identity, totals in sorted(
                projects.items(), key=lambda item: (-item[1].tokens, item[0]),
            )
        ],
        "local_trend": trend,
    }


def _quota_trend(
    db: sqlite3.Connection, cycle: sqlite3.Row, as_of: int,
) -> list[dict[str, Any]]:
    first = cycle["first_observed_at_us"]
    duration = max(1, cycle["last_observed_at_us"] - first + 1)
    width = (duration + MAX_TREND_POINTS - 1) // MAX_TREND_POINTS
    rows = db.execute("""WITH available AS (
        SELECT o.id,o.observed_at_us,o.used_bp FROM codex_quota_cycle_samples m
        JOIN codex_quota_observations o ON o.id=m.observation_id
        WHERE m.cycle_id=:cycle AND o.observed_at_us<:until
    ), ranked AS (
        SELECT a.*,ROW_NUMBER() OVER (PARTITION BY (a.observed_at_us-:first)/:width
            ORDER BY a.observed_at_us DESC,a.id DESC) AS representative FROM available a
    ) SELECT observed_at_us,used_bp FROM ranked
    WHERE representative=1 OR id=:first_id ORDER BY observed_at_us,id""", {
        "cycle": cycle["id"], "first": first, "width": width,
        "first_id": cycle["first_observation_id"], "until": (as_of + 1) * SECOND,
    })
    return [{"time": _iso(row[0]), "used_percent": row[1] / 100} for row in rows]


def read_cycle(
    store: Store, cycle_id: str, *, project_id: str = "all", model: str = "all",
) -> dict[str, Any]:
    as_of = _captured_second()
    with store.read_connection() as db:
        _filters(db, project_id, model)
        cycle = _cycle_row(db, cycle_id)
        statistics = _detail_statistics(db, cycle, as_of, project_id, model)
        return {
            "cycle": _cycle_summary(cycle, as_of, statistics["original"]),
            "quota_revision": _quota_revision(db),
            "revision": _selection(store, db, as_of, cycle_id, project_id, model),
            "as_of": _iso(as_of * SECOND),
            "summary": statistics["summary"],
            "options": statistics["options"],
            "projects": statistics["projects"],
            "trend": {
                "quota": _quota_trend(db, cycle, as_of),
                "local": statistics["local_trend"],
            },
        }


def _neighbors(db: sqlite3.Connection, cycle: sqlite3.Row) -> list[sqlite3.Row]:
    neighbors = [cycle]
    for operator, order in (("<", "DESC"), (">", "ASC")):
        nearby = db.execute("""SELECT * FROM codex_quota_cycles WHERE visible=1
            AND (first_observed_at_us,id)""" + operator + """(?,?)
            ORDER BY first_observed_at_us """ + order + ",id " + order + " LIMIT 1",
            (cycle["first_observed_at_us"], cycle["id"]),
        ).fetchone()
        if nearby is not None:
            neighbors.append(nearby)
    return neighbors


def _details_row(
    row: sqlite3.Row, neighbors: list[sqlite3.Row], as_of: int,
) -> dict[str, Any]:
    candidates: set[str] = set()
    if row["basis"] == "pending":
        candidates.update((row["paired_ids"] or "").split(","))
        candidates.discard("")
        for related in neighbors:
            limits = _limits(related, as_of)
            if row["time_high"] >= limits.low and row["time_low"] < limits.high:
                candidates.add(related["id"])
    return {
        "record_key": row["record_key"],
        "time": _iso(row["time_low"]),
        "project_id": row["project_id"] or None,
        "project_name": row["project_name"] or "未归属",
        "model": row["model"],
        "sources": [
            name for name in ("windows", "wsl") if row["on_" + name]
        ],
        "total_tokens": row["total_tokens"],
        "fresh_input_tokens": row["fresh_input_tokens"],
        "output_tokens": row["output_tokens"],
        "cache_read_tokens": row["cache_read_tokens"],
        "cache_creation_tokens": row["cache_creation_tokens"],
        "basis": row["basis"],
        "candidate_cycle_ids": sorted(candidates),
    }


def read_details(
    store: Store, cycle_id: str, *, project_id: str = "all", model: str = "all",
    view: str = "matched", cursor: str | None = None, size: int = 50,
    as_of: str | None = None, revision: str | None = None,
) -> dict[str, Any]:
    size = _size(size)
    if view not in {"matched", "pending"}:
        raise AppError("invalid_quota_filter", "请选择已归入或待核对的明细。")
    position = _decode_cursor(cursor)
    captured = position.as_of if position is not None else _captured_second()
    if as_of is not None:
        requested = _as_of(as_of)
        if position is not None and requested != captured:
            raise _stale_query()
        captured = requested
    with store.read_connection() as db:
        _filters(db, project_id, model)
        selection = _selection(store, db, captured, cycle_id, project_id, model)
        page_selection = content_hash([selection, view])
        if (revision is not None and revision != selection
                or position is not None and position.selection != page_selection):
            raise _stale_query()
        cycle = _cycle_row(db, cycle_id)
        sql, params = _members(cycle, captured, project_id, model, position)
        previous = position is not None and position.previous
        order = "ASC" if previous else "DESC"
        comparator = "=" if view == "pending" else "!="
        rows = db.execute(sql + f"""SELECT m.*,p.name AS project_name FROM members m
            LEFT JOIN projects p ON p.id=m.project_id WHERE m.basis{comparator}'pending'
            ORDER BY m.event_time {order},m.record_key {order} LIMIT :page_size""",
            {**params, "page_size": size + 1},
        ).fetchall()
        more = len(rows) > size
        rows = rows[:size]
        if previous:
            rows.reverse()
        has_previous, has_next = (more, bool(position)) if previous else (bool(position), more)
        neighbors = _neighbors(db, cycle) if view == "pending" and rows else []
        results = [_details_row(row, neighbors, captured) for row in rows]
        references = sorted({key for row in results for key in row["candidate_cycle_ids"]})
        descriptors = []
        if references:
            referenced = db.execute(
                _CYCLE_SELECT + " AND c.id IN (SELECT value FROM json_each(?))"
                " ORDER BY c.first_observed_at_us,c.id", (json.dumps(references),),
            )
            descriptors = [_cycle_descriptor(item, captured) for item in referenced]
        return {
            "rows": results,
            "candidate_cycles": descriptors,
            "prev_cursor": _encode_cursor(
                page_selection, captured, rows[0]["event_time"], rows[0]["record_key"], True,
            ) if rows and has_previous else None,
            "next_cursor": _encode_cursor(
                page_selection, captured, rows[-1]["event_time"], rows[-1]["record_key"],
            ) if rows and has_next else None,
        }


def read_evidence(store: Store, cycle_id: str) -> dict[str, Any]:
    as_of = _captured_second()
    with store.read_connection() as db:
        cycle = _cycle_row(db, cycle_id)
        summary = _cycle_summary(cycle, as_of, _totals(db, *_members(cycle, as_of)))
        events = []
        if cycle["start_earliest_us"] is not None:
            exact = cycle["start_earliest_us"] == cycle["start_latest_us"]
            events.append({
                "time": _iso(cycle["start_earliest_us"]),
                "label": "周期切点" if exact else "最早可能开始",
                "detail": "采样时间与原定到期一致。" if exact else "此后可能已发生额度刷新。",
            })
        events.append({
            "time": _iso(cycle["first_observed_at_us"]),
            "label": "首次观测",
            "detail": "从这一时刻有本周期的主周额度快照。",
        })
        if cycle["natural"]:
            events.append({
                "time": None, "label": "按期推断",
                "detail": "旧窗口预计到期时间落在观察到的切换区间内。",
            })
        if cycle["manual_kind"]:
            names = {"natural": "自然到期", "card": "重置卡", "direct": "OpenAI 直接重置"}
            events.append({
                "time": _iso(_timestamp_us(cycle["confirmed_at"])),
                "label": "人工确认",
                "detail": "用户已核实开启方式为" + names[cycle["manual_kind"]] + "。",
            })
        events.append({
            "time": _iso(cycle["last_observed_at_us"]),
            "label": "最后一次观测",
            "detail": f"该快照的主周额度已用 {cycle['used_bp'] / 100:g}%。",
        })
        if cycle["end_latest_us"] is not None:
            events.append({
                "time": _iso(cycle["end_latest_us"]),
                "label": "下一周期已观测",
                "detail": "下一额度窗口的观测为本周期提供结束依据。",
            })
        if cycle["end_earliest_us"] is not None and cycle["end_latest_us"] is None:
            events.append({
                "time": None, "label": "结束时间证据缺口",
                "detail": "两段有效观测之间可能有其他周额度窗口。",
            })
        return {"cycle": summary, "quota_revision": _quota_revision(db), "events": events}


def set_reason(
    store: Store, cycle_id: str, kind: str | None, *, expected_revision: int,
) -> dict[str, Any]:
    if kind is not None and kind not in MANUAL_KINDS:
        raise AppError("invalid_quota_filter", "未知的周期开启方式。")
    if type(expected_revision) is not int or expected_revision < 0:
        raise AppError("invalid_quota_filter", "请输入有效的周期统计版本。")
    with store._transaction():
        db = store._db
        revision = _quota_revision(db)
        if revision != expected_revision:
            raise AppError("stale_quota_revision", "周期依据已更新，请刷新后再确认。", 409)
        cycle = _cycle_row(db, cycle_id)
        if cycle["manual_kind"] == kind:
            return {"quota_revision": revision}
        updated = revision + 1
        db.execute("""INSERT INTO codex_quota_reason_events(
            cycle_id,kind,confirmed_at,quota_revision) VALUES(?,?,?,?)""",
            (cycle_id, kind, store._now(), updated))
        db.execute("UPDATE settings SET value=? WHERE key='quota_revision'", (str(updated),))
        return {"quota_revision": updated}
