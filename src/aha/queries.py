"""Indexed ledger queries, exact cached summaries and revision-bound keyset pages."""

from __future__ import annotations

import base64
import json
import sqlite3
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import time_ranges
from .domain import (
    BEIJING,
    USAGE_PROJECTION_SCHEMA_VERSION,
    AppError,
    canonical_bytes,
    content_hash,
    parse_date,
)
from .migrations import SCHEMA_VERSION

if TYPE_CHECKING:
    from .storage import Store

TOKENS = (
    "fresh_input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "total_tokens",
)
TREND_MAX_POINTS = 31
DIRECTORY_LIST_LIMIT = 1000


def validate_analysis(
    store: Store,
    analysis: dict[str, Any],
    connection: sqlite3.Connection | None = None,
) -> None:
    if connection is None:
        with store.read_connection() as reader:
            validate_analysis(store, analysis, reader)
            return
    revisions = store.revisions(connection)
    if any(analysis.get(field) != version for field, version in revisions.items()):
        raise AppError("analysis_expired", "用量或归属已变化，请更新预览后重试。", 409)


def _filters(
    analysis: dict[str, Any], alias: str = "r", *, rows: bool = True,
    period_column: str = "day",
) -> tuple[str, list[Any]]:
    if rows:
        interval = time_ranges.from_analysis(analysis)
        if "time_range" not in analysis and interval.end_date == date.max:
            raise AppError("invalid_date_range", "结束日期超出支持范围。")
        where = f"{alias}.event_time>=? AND {alias}.event_time<?"
        parameters: list[Any] = [interval.start_epoch, interval.end_exclusive_epoch]
    else:
        where = f"{alias}.{period_column}>=? AND {alias}.{period_column}<=?"
        parameters = [analysis["start_date"], analysis["end_date"]]
    project = analysis.get("project_id", "all")
    if project != "all":
        where += f" AND {alias}.project_id=?"
        parameters.append("" if project == "unassigned" else project)
    if rows:
        where += f" AND {alias}.suppressed=0"
    return where, parameters


def _statistics_source(
    analysis: dict[str, Any], *, daily: bool = False
) -> tuple[str, list[Any]]:
    """Disjoint full-month/day projections plus at most two indexed detail edges."""
    interval = time_ranges.from_analysis(analysis)
    full_days = interval.full_days()
    ranges: list[tuple[str, str, date, date]] = []
    if full_days is not None:
        start, end = full_days
        ranges = ([('daily_usage_stats', 'day', start, end)] if daily else
                  _month_day_ranges(start, end))
    source, parameters = _statistics_ranges(analysis, ranges, interval.partial_days())
    return source, parameters


def _month_day_ranges(start: date, end: date) -> list[tuple[str, str, date, date]]:
    ranges: list[tuple[str, str, date, date]] = []
    if start.day != 1:
        edge_end = min(end, date(start.year, start.month, monthrange(start.year, start.month)[1]))
        ranges.append(("daily_usage_stats", "day", start, edge_end))
        if edge_end == end:
            return ranges
        start = edge_end + timedelta(days=1)
    full_end: date | None
    if end.day == monthrange(end.year, end.month)[1]:
        full_end = end
    else:
        end_month_start = end.replace(day=1)
        full_end = end_month_start - timedelta(days=1) if end_month_start != date.min else None
    if full_end is not None and start <= full_end:
        ranges.append(("monthly_usage_stats", "month", start, full_end))
    if full_end != end:
        ranges.append(("daily_usage_stats", "day", max(start, end.replace(day=1)), end))
    return ranges


def _statistics_ranges(
    analysis: dict[str, Any], ranges: list[tuple[str, str, date, date]],
    partials: list[tuple[int, int, date]],
) -> tuple[str, list[Any]]:
    from .decimal_sql import USAGE_TOTAL_FIELDS

    columns = ",".join(("project_id", "model", "kind", "state", "row_count", *USAGE_TOTAL_FIELDS))
    pieces = []
    parameters: list[Any] = []
    for table, period, first, last in ranges:
        bounds = {
            **analysis,
            "start_date": first.isoformat()[:7] if period == "month" else first.isoformat(),
            "end_date": last.isoformat()[:7] if period == "month" else last.isoformat(),
        }
        where, values = _filters(bounds, "s", rows=False, period_column=period)
        day = "day" if period == "day" else "month||'-01' AS day"
        pieces.append(f"SELECT {day},{columns} FROM {table} s WHERE {where}")
        parameters.extend(values)
    for first_second, end_second, _day in partials:
        where = "r.event_time>=? AND r.event_time<? AND r.suppressed=0"
        values = [first_second, end_second]
        project = analysis.get("project_id", "all")
        if project != "all":
            where += " AND r.project_id=?"
            values.append("" if project == "unassigned" else project)
        aggregates = ",".join(f"integer_sum(r.{key}) AS {key}"
                              for key in TOKENS)
        pieces.append(f"""SELECT r.day,r.project_id,r.model,r.kind,
            r.availability_state AS state,COUNT(*) AS row_count,
            integer_sum(r.request_count) AS record_count,
            integer_sum(CASE WHEN r.pricing_status='unpriced' THEN r.request_count ELSE '0' END)
              AS unpriced_count,{aggregates},decimal_sum(r.total_cost_usd) AS total_cost_usd
            FROM usage_records r WHERE {where}
            GROUP BY r.day,r.project_id,r.model,r.kind,r.availability_state""")
        parameters.extend(values)
    return "(" + " UNION ALL ".join(pieces) + ") s", parameters


def _finish_summary(values: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        key: int(values.get(key) or 0)
        for key in ("record_count", "detail_count", "unpriced_count", *TOKENS)
    }
    result["total_cost_usd"] = values.get("total_cost_usd") or "0"
    result["source_grain"] = "detail" if result["detail_count"] else "empty"
    return result


def _trend_buckets(
    start: date, end: date
) -> tuple[str, str, list[int], list[tuple[str | int, date, date]]]:
    days = (end - start).days + 1
    if days <= TREND_MAX_POINTS:
        dates = [start + timedelta(days=offset) for offset in range(days)]
        return "day", "s.day", [], [(day.isoformat(), day, day) for day in dates]

    first_month = start.year * 12 + start.month - 1
    last_month = end.year * 12 + end.month - 1
    months = last_month - first_month + 1
    if months <= TREND_MAX_POINTS:
        month_bounds: list[tuple[str | int, date, date]] = []
        for position in range(first_month, last_month + 1):
            year, month_index = divmod(position, 12)
            month = month_index + 1
            first = date(year, month, 1)
            last = date(year, month, monthrange(year, month)[1])
            month_bounds.append((first.isoformat()[:7], max(start, first), min(end, last)))
        return "month", "substr(s.day,1,7)", [], month_bounds

    years = end.year - start.year + 1
    years_per_point = (years + TREND_MAX_POINTS - 1) // TREND_MAX_POINTS
    year_bounds: list[tuple[str | int, date, date]] = [
        (position, max(start, date(year, 1, 1)),
         min(end, date(min(end.year, year + years_per_point - 1), 12, 31)))
        for position, year in enumerate(range(start.year, end.year + 1, years_per_point))
    ]
    return (
        "year", "(CAST(substr(s.day,1,4) AS INTEGER)-?)/?",
        [start.year, years_per_point], year_bounds,
    )


def analysis_trend(store: Store, analysis: dict[str, Any]) -> dict[str, Any]:
    interval = time_ranges.from_analysis(analysis)
    grain, period, period_parameters, bounds = _trend_buckets(
        interval.start_date, interval.end_date
    )
    source, parameters = _statistics_source(analysis, daily=grain == "day")
    with store.read_connection() as connection:
        validate_analysis(store, analysis, connection)
        totals = {
            row["period"]: row for row in connection.execute(
                f"""SELECT {period} AS period,decimal_sum(s.total_cost_usd) AS total_cost_usd,
                  integer_sum(s.record_count) AS record_count,
                  integer_sum(s.unpriced_count) AS unpriced_count
                FROM {source} WHERE s.state='available' GROUP BY period""",
                [*period_parameters, *parameters],
            )
        }
    points = []
    for key, first, last in bounds:
        row = totals.get(key)
        points.append({
            "start_date": first.isoformat(),
            "end_date": last.isoformat(),
            "total_cost_usd": row["total_cost_usd"] if row is not None else "0",
            "record_count": int(row["record_count"]) if row is not None else 0,
            "unpriced_count": int(row["unpriced_count"]) if row is not None else 0,
        })
    return {"grain": grain, "points": points}


def _summary_groups(
    connection: sqlite3.Connection, analysis: dict[str, Any]
) -> list[dict[str, Any]]:
    from .decimal_sql import USAGE_TOTAL_FIELDS

    source, parameters = _statistics_source(analysis)
    sql = f"""SELECT usage_groups(state,kind,row_count,{','.join(USAGE_TOTAL_FIELDS)})
        FROM {source}"""
    encoded = connection.execute(sql, parameters).fetchone()[0]
    return list(json.loads(encoded)) if encoded is not None else []


def _verified_summary(groups: list[dict[str, Any]]) -> dict[str, Any]:
    from .decimal_sql import DecimalSum

    totals: dict[str, Any] = {
        key: 0 for key in ("record_count", "detail_count", "unpriced_count", *TOKENS)
    }
    cost = DecimalSum()
    for row in groups:
        if row["state"] != "available":
            continue
        for key in ("record_count", "unpriced_count", *TOKENS):
            totals[key] += int(row[key] or 0)
        totals["detail_count"] += int(row["row_count"])
        cost.step(row["total_cost_usd"])
    totals["total_cost_usd"] = cost.finalize()
    return _finish_summary(totals)


def _assignment_coverage(
    connection: sqlite3.Connection, analysis: dict[str, Any]
) -> dict[str, Any]:
    """Describe unassigned verified usage in the period, independently of its project filter."""
    unassigned = {**analysis, "project_id": "unassigned"}
    summary = _verified_summary(_summary_groups(connection, unassigned))
    return {
        "scope": "period",
        "status": "incomplete" if summary["detail_count"] else "complete",
        "unassigned_detail_count": summary["detail_count"],
        "unassigned_record_count": summary["record_count"],
        "unassigned_cost_usd": summary["total_cost_usd"],
    }


def analyze(
    store: Store,
    start_date: str,
    end_date: str,
    project_id: str = "all",
) -> dict[str, Any]:
    captured = time_ranges.current_time()
    interval = time_ranges.legacy_dates(
        start_date, end_date, resolved_at=captured.isoformat(timespec="seconds")
    )
    with store.read_connection() as connection:
        return _analyze(store, connection, interval, project_id)


def analyze_time_range(
    store: Store,
    time_range: Any,
    project_id: str = "all",
) -> dict[str, Any]:
    captured = time_ranges.current_time()
    with store.read_connection() as connection:
        coverage = None
        if isinstance(time_range, dict) and time_range.get("preset") == "all":
            first = connection.execute(
                "SELECT day FROM daily_usage_stats ORDER BY day LIMIT 1"
            ).fetchone()
            last = connection.execute(
                "SELECT day FROM daily_usage_stats ORDER BY day DESC LIMIT 1"
            ).fetchone()
            if first and last:
                coverage = (first[0], last[0])
        interval = time_ranges.resolve(time_range, now=captured, coverage=coverage)
        return _analyze(store, connection, interval, project_id)


def _analyze(
    store: Store, connection: sqlite3.Connection, interval: time_ranges.TimeRange,
    project_id: str,
) -> dict[str, Any]:
    project = connection.execute(
        "SELECT name FROM projects WHERE id=?", (project_id,)
    ).fetchone()
    if project_id not in {"all", "unassigned"} and project is None:
        raise AppError("project_not_found", "所选项目不存在。", 404)
    result: dict[str, Any] = {
        "start_date": interval.start_date.isoformat(),
        "end_date": interval.end_date.isoformat(),
        "project_id": project_id,
        "project_name": "全部项目"
        if project_id == "all"
        else "未归属"
        if project_id == "unassigned"
        else project[0],
        "timezone": "Asia/Shanghai",
        "schema_version": USAGE_PROJECTION_SCHEMA_VERSION,
        "usage_projection_schema_version": USAGE_PROJECTION_SCHEMA_VERSION,
        "ledger_schema_version": SCHEMA_VERSION,
        "source": {"kind": "ledger", "name": "本地台账"},
        **store.revisions(connection),
    }
    try:
        result["time_range"] = interval.as_dict()
    except OverflowError:
        pass  # Preserve only the legacy max-date summary path.
    grouped = _summary_groups(connection, result)
    result["summary"] = _verified_summary(grouped)
    result["row_counts"] = {"detail": sum(int(row["row_count"]) for row in grouped)}
    pending = sum(int(row["row_count"]) for row in grouped if row["state"] == "pending")
    result["pending_count"] = pending
    result["summary_complete"] = not pending
    result["assignment_coverage"] = _assignment_coverage(connection, result)
    result["unassigned_count"] = result["assignment_coverage"]["unassigned_record_count"]
    result["unassigned_record_count"] = result["unassigned_count"]
    result["warnings"] = ["参考费用使用台账已保存的金额。"]
    if pending:
        result["warnings"].append("部分用量待核对，合计仅含已核实部分。")
    if not result["summary"]["record_count"]:
        result["warnings"].append("当前条件没有可统计用量，无记录不能证明零消耗。")
    result["selection_hash"] = content_hash(
        {
            "time_range": interval.identity(),
            "project_id": project_id,
            "data_revision": result["data_revision"],
            "classification_revision": result["classification_revision"],
        }
    )
    result["counts"] = {"detail_count": result["summary"]["detail_count"]}
    return result

def _enrich_row(
    store: Store, connection: sqlite3.Connection, row: sqlite3.Row
) -> dict[str, Any]:
    result = dict(store._decode(row["payload_json"]))
    result.update(
        {
            "kind": row["kind"],
            "record_key": row["record_key"],
            "version_id": row["version_id"],
            "content_fingerprint": row["content_hash"],
            "date": row["day"],
            "time": datetime.fromtimestamp(row["event_time"], BEIJING).isoformat(),
            "project_id": row["project_id"] or None,
            "project_name": row["project_name"] or "未归属",
            "assignment_origin": row["assignment_origin"],
            "cwd": row["cwd"],
            "fresh_input_tokens": int(row["fresh_input_tokens"]),
            "total_tokens": int(row["total_tokens"]),
            "pricing_status": row["pricing_status"],
            "usage_state": row["availability_state"],
            "usage_reason": row["usage_reason"],
            "scope_key": row["scope_key"],
            "semantic_key": row["semantic_key"],
        }
    )
    if result.get("data_source") == "codex_native":
        basis = connection.execute(
            "SELECT pricing_basis FROM codex_event_evidence WHERE version_id=? "
            "AND pricing_basis IS NOT NULL ORDER BY evidence_hash LIMIT 1",
            (row["version_id"],),
        ).fetchone()
        if basis:
            result["pricing_basis"] = basis[0]
    return result


def iter_analysis_rows(
    store: Store, analysis: dict[str, Any], connection: sqlite3.Connection | None = None
) -> Iterator[dict[str, Any]]:
    if connection is None:
        with store.read_connection() as reader:
            yield from iter_analysis_rows(store, analysis, reader)
        return
    validate_analysis(store, analysis, connection)
    where, parameters = _filters(analysis)
    cursor = connection.execute(
        (
            "SELECT r.*,v.payload_json,p.name AS project_name FROM usage_reco"
            "rds r JOIN usage_versions v ON v.id=r.version_id LEFT JOIN proje"
            "cts p ON p.id=r.project_id WHERE "
        )
        + where
        + " ORDER BY r.event_time,r.record_key",
        parameters,
    )
    while rows := cursor.fetchmany(512):
        for row in rows:
            yield _enrich_row(store, connection, row)


def _cursor_decode(value: str | None, analysis: dict[str, Any], kind: str) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(base64.urlsafe_b64decode(value.encode()).decode())
        if (
            parsed["selection"] != analysis["selection_hash"]
            or parsed["kind"] != kind
            or (kind != "models" and parsed.get("order") != "desc")
        ):
            raise ValueError
        return dict(parsed)
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise AppError("invalid_cursor", "分页依据无效，请更新预览。", 409) from exc


def _cursor_encode(analysis: dict[str, Any], kind: str, values: list[Any], direction: str) -> str:
    state = {
        "selection": analysis["selection_hash"],
        "kind": kind,
        "values": values,
        "direction": direction,
    }
    if kind != "models":
        state["order"] = "desc"
    return base64.urlsafe_b64encode(canonical_bytes(state)).decode()


def _daily_view(analysis: dict[str, Any], day: str) -> dict[str, Any]:
    selected = parse_date(day)
    interval = time_ranges.from_analysis(analysis)
    if not interval.start_date <= selected <= interval.end_date:
        raise AppError("invalid_date", "所选日期不在当前预览内。")
    view = {
        **analysis, "start_date": day, "end_date": day,
        "selection_hash": content_hash({"selection": analysis["selection_hash"], "day": day}),
    }
    if analysis.get("time_range") is not None:
        midnight = time_ranges.midnight(selected)
        view["time_range"] = replace(
            interval,
            start_epoch=max(interval.start_epoch, midnight),
            end_exclusive_epoch=min(interval.end_exclusive_epoch, midnight + 86400),
        ).as_dict()
    return view


def analysis_details(
    store: Store,
    analysis: dict[str, Any],
    *,
    cursor: str | None = None,
    size: int = 50,
    kind: str = "detail",
    day: str | None = None,
) -> dict[str, Any]:
    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or not 1 <= size <= 200
        or kind not in {"detail", "daily", "models"}
    ):
        raise AppError("invalid_page", "分页参数无效。")
    if day is not None:
        if kind != "daily":
            raise AppError("invalid_grain", "按日期筛选只适用于每日汇总。")
        analysis = _daily_view(analysis, day)
    state = _cursor_decode(cursor, analysis, kind)
    with store.read_connection() as connection:
        validate_analysis(store, analysis, connection)
        if kind in {"daily", "models"}:
            return _aggregate_page(store, connection, analysis, state, size, kind)
        where, parameters = _filters(analysis)
        backwards = state.get("direction") == "previous"
        if state:
            values = state["values"]
            if (
                not isinstance(values, list)
                or len(values) != 2
                or not isinstance(values[0], int)
                or not isinstance(values[1], str)
            ):
                raise AppError("invalid_cursor", "分页依据无效。", 409)
            # SQLite may choose the scalar date bound as its index seek and then
            # test the tuple for every skipped row. Tighten that existing bound
            # to the cursor second; the tuple still orders keys within a second.
            if backwards:
                parameters[0] = max(parameters[0], values[0])
            else:
                parameters[1] = min(parameters[1], values[0] + 1)
            where += " AND (r.event_time,r.record_key)" + (">" if backwards else "<") + "(?,?)"
            parameters.extend(values)
        order = "ASC" if backwards else "DESC"
        raw = connection.execute(
            f"""SELECT r.*,v.payload_json,p.name AS project_name FROM usage_records r
            JOIN usage_versions v ON v.id=r.version_id
            LEFT JOIN projects p ON p.id=r.project_id WHERE {where}
            ORDER BY r.event_time {order},r.record_key {order} LIMIT ?""",
            [*parameters, size + 1],
        ).fetchall()
        more = len(raw) > size
        raw = raw[:size]
        if backwards:
            raw.reverse()
        rows = [_enrich_row(store, connection, row) for row in raw]
        has_previous, has_next = (more, bool(state)) if backwards else (bool(state), more)
        next_cursor = (
            _cursor_encode(analysis, kind, [raw[-1]["event_time"], raw[-1]["record_key"]], "next")
            if raw and has_next
            else None
        )
        previous_cursor = (
            _cursor_encode(analysis, kind, [raw[0]["event_time"], raw[0]["record_key"]], "previous")
            if raw and has_previous
            else None
        )
        total = analysis.get("row_counts", {}).get(kind, 0)
        return {
            "rows": rows,
            "total": total,
            "next_cursor": next_cursor,
            "previous_cursor": previous_cursor,
        }


def _aggregate_sql(
    analysis: dict[str, Any], kind: str, state: dict[str, Any] | None = None,
    *, newest_first: bool = False,
) -> tuple[str, list[Any], list[str]]:
    backwards = bool(state and state.get("direction") == "previous")
    descending = not newest_first if backwards else newest_first
    if kind == "models" or time_ranges.from_analysis(analysis).partial_days():
        source, parameters = _statistics_source(analysis, daily=kind == "daily")
        where = "s.state='available'"
    else:
        source = "daily_usage_stats s"
        where, parameters = _filters(analysis, "s", rows=False)
        where += " AND s.state='available'"
    columns = ["day", "project_id", "model"] if kind == "daily" else ["model"]
    fields = ",".join(columns)
    if state:
        values = state.get("values")
        if (not isinstance(values, list) or len(values) != len(columns)
                or not all(isinstance(v, str) for v in values)):
            raise AppError("invalid_cursor", "分页依据无效。", 409)
        operator = "<" if descending else ">"
        where += (f" AND ({fields}){operator}(" + ",".join("?" for _ in columns) + ")")
        parameters.extend(values)
    aggregates = ",".join(f"integer_sum({key}) AS {key}" for key in TOKENS)
    sql = f"""SELECT {fields},integer_sum(record_count) AS record_count,
        SUM(row_count) AS detail_count,
        decimal_sum(total_cost_usd) AS total_cost_usd,
        integer_sum(unpriced_count) AS unpriced_count,{aggregates}
        FROM {source} WHERE {where} GROUP BY {fields} ORDER BY """
    order = "DESC" if descending else "ASC"
    sql += ",".join(f"{column} {order}" for column in columns)
    return sql, parameters, columns


def _aggregate_row(row: sqlite3.Row, names: dict[str, str], kind: str) -> dict[str, Any]:
    return {**dict(row), **_finish_summary(dict(row)),
            "date": row["day"] if kind == "daily" else None,
            "project_name": names.get(row["project_id"], "未归属") if kind == "daily" else None}


def _aggregate_page(store: Store, connection: sqlite3.Connection, analysis: dict[str, Any],
                    state: dict[str, Any], size: int, kind: str) -> dict[str, Any]:
    sql, parameters, columns = _aggregate_sql(analysis, kind, state, newest_first=kind == "daily")
    raw = connection.execute(sql + " LIMIT ?", [*parameters, size + 1]).fetchall()
    more, raw = len(raw) > size, raw[:size]
    backwards = state.get("direction") == "previous"
    if backwards:
        raw.reverse()
    names = {row["id"]: row["name"] for row in connection.execute("SELECT id,name FROM projects")}
    rows = [_aggregate_row(row, names, kind) for row in raw]
    has_previous, has_next = (more, bool(state)) if backwards else (bool(state), more)
    return {
        "rows": rows,
        "total": None,
        "next_cursor": (
            _cursor_encode(analysis, kind, [raw[-1][c] for c in columns], "next")
            if raw and has_next else None
        ),
        "previous_cursor": (
            _cursor_encode(analysis, kind, [raw[0][c] for c in columns], "previous")
            if raw and has_previous else None
        ),
    }


def iter_analysis_daily(store: Store, analysis: dict[str, Any],
                        connection: sqlite3.Connection | None = None) -> Iterator[dict[str, Any]]:
    if connection is None:
        with store.read_connection() as reader:
            yield from iter_analysis_daily(store, analysis, reader)
        return
    validate_analysis(store, analysis, connection)
    sql, parameters, _ = _aggregate_sql(analysis, "daily")
    names = {row["id"]: row["name"] for row in connection.execute("SELECT id,name FROM projects")}
    cursor = connection.execute(sql, parameters)
    while rows := cursor.fetchmany(512):
        for row in rows:
            yield _aggregate_row(row, names, "daily")


def directory_session_counts(
    connection: sqlite3.Connection, *, limit: int = -1,
) -> sqlite3.Cursor:
    return connection.execute(
        "SELECT cwd AS path,COUNT(*) AS session_count FROM sessions"
        " WHERE status='matched' AND cwd IS NOT NULL GROUP BY cwd ORDER BY cwd LIMIT ?",
        (limit,),
    )


def ledger_status(store: Store) -> dict[str, Any]:
    with store.read_connection() as connection:
        counts = connection.execute(
            """SELECT SUM(row_count) AS n,
            SUM(CASE WHEN state='pending' THEN row_count ELSE 0 END) AS pending,
            integer_sum(CASE WHEN state='available' THEN record_count ELSE '0' END) AS represented
            FROM monthly_usage_stats"""
        ).fetchone()
        pending = counts["pending"] or 0
        first_day = connection.execute(
            "SELECT day FROM daily_usage_stats ORDER BY day LIMIT 1"
        ).fetchone()
        last_day = connection.execute(
            "SELECT day FROM daily_usage_stats ORDER BY day DESC LIMIT 1"
        ).fetchone()
        latest_success = connection.execute(
            "SELECT * FROM sync_runs WHERE state='completed' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        latest_attempt = connection.execute(
            "SELECT * FROM sync_runs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        directories = [
            dict(row)
            for row in directory_session_counts(connection, limit=DIRECTORY_LIST_LIMIT)
        ]
        metadata = connection.execute(
            "SELECT COUNT(*),COALESCE(SUM(status='matched'),0) FROM sessions"
        ).fetchone()

        def run(row: sqlite3.Row | None) -> dict[str, Any] | None:
            return (
                None
                if row is None
                else {
                    "id": row["id"],
                    "state": row["state"],
                    "started_at": row["started_at"],
                    "completed_at": row["completed_at"],
                    "error_code": row["error_code"],
                    "error_message": row["error_message"],
                    **store._decode(row["result_json"]),
                }
            )

        return {
            **store.revisions(connection),
            "counts": {
                "detail_count": counts["n"] or 0,
                "record_count": int(counts["represented"] or 0),
                "pending_count": pending,
            },
            "pending_count": pending,
            "coverage": {"start_date": first_day[0] if first_day else None,
                         "end_date": last_day[0] if last_day else None},
            "last_sync": run(latest_success),
            "last_attempt": run(latest_attempt),
            "last_successful_sync_at": latest_success["completed_at"] if latest_success else None,
            "directories": directories,
            "metadata_coverage": {
                "total_sessions": metadata[0],
                "matched_sessions": metadata[1],
                "error_count": 0,
            },
        }
