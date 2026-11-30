"""Display preferences for recognized work directories."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Any

from .domain import AppError
from .project_links import directory_rules, match_directory
from .projects import canonical_path
from .queries import DIRECTORY_LIST_LIMIT, directory_session_counts

if TYPE_CHECKING:
    from .storage import Store

VISIBILITY_KEY = "project_directory_visibility"


def _visibility(store: Store, connection: sqlite3.Connection) -> tuple[int, dict[str, str]]:
    row = connection.execute(
        "SELECT value FROM settings WHERE key=?", (VISIBILITY_KEY,)
    ).fetchone()
    if row is None:
        return 0, {}
    settings = store._decode(row[0])
    try:
        revision, hidden = settings["revision"], settings["hidden"]
        if (type(revision) is not int or revision < 0 or not isinstance(hidden, dict)
                or any(canonical_path(path) != key for key, path in hidden.items())):
            raise ValueError
    except (AppError, KeyError, TypeError, ValueError):
        raise AppError("storage_damaged", "目录显示设置无法读取，请检查本地资料。", 409) from None
    return revision, hidden


def _known_directories(
    connection: sqlite3.Connection, *, only: set[str] | None = None,
) -> dict[str, tuple[str, int]]:
    directories: dict[str, tuple[str, int]] = {}
    with closing(directory_session_counts(connection)) as rows:
        for path, count in rows:
            try:
                key = canonical_path(path)
            except AppError:
                continue
            if only is not None and key not in only:
                continue
            label, previous_count = directories.get(key, (path, 0))
            directories[key] = (label, previous_count + count)
    return directories


def directory_view(store: Store) -> dict[str, Any]:
    with store.read_connection() as connection:
        revision, hidden = _visibility(store, connection)
        rules = directory_rules(connection)
        known = _known_directories(connection)
        visible: list[dict[str, str | int | None]] = []
        truncated = False
        for key, (path, count) in known.items():
            owner = match_directory(path, rules)
            if key in hidden and owner is None:
                continue
            if len(visible) == DIRECTORY_LIST_LIMIT:
                truncated = True
                break
            visible.append({
                "key": key, "path": path, "session_count": count, "project_id": owner,
            })
        configured: list[dict[str, str]] = []
        names: dict[str, str] = {}
        for project_id, name, paths in connection.execute(
            "SELECT id,name,directories_json FROM projects ORDER BY name,id"
        ):
            names[project_id] = name
            configured.extend(
                {"key": canonical_path(path), "path": path, "project_id": project_id}
                for path in store._decode(paths)
            )
        return {
            "visibility_revision": revision,
            "directories": visible,
            "directories_truncated": truncated,
            "configured_directories": configured,
            "project_names": names,
            "hidden_directories": [
                {
                    "key": key, "path": path, "project_id": match_directory(path, rules),
                    "session_count": known[key][1] if key in known else 0,
                }
                for key, path in sorted(hidden.items())
            ],
        }


def update_visibility(store: Store, request: dict[str, Any]) -> dict[str, int]:
    action = request.get("action")
    paths = request.get("paths")
    expected = request.get("expected_revision")
    if (action not in ("hide", "restore") or type(expected) is not int or expected < 0
            or not isinstance(paths, list) or not 1 <= len(paths) <= DIRECTORY_LIST_LIMIT):
        raise AppError(
            "invalid_directory_visibility", "请选择要隐藏或恢复的目录，每次最多 1,000 个。",
        )
    keys = {canonical_path(path) for path in paths}
    with store._transaction():
        connection = store._db
        revision, hidden = _visibility(store, connection)
        changed = keys - hidden.keys() if action == "hide" else keys & hidden.keys()
        if changed and expected != revision:
            raise AppError(
                "stale_directory_visibility", "目录显示设置已更新。请核对最新清单后重试。", 409,
            )
        if action == "hide":
            known = _known_directories(connection, only=keys)
            rules = directory_rules(connection)
            if any(key not in known or match_directory(known[key][0], rules) for key in keys):
                raise AppError(
                    "directory_not_hideable",
                    "部分目录已关联项目或不在当前清单。本次目录设置未更新，请重新选择。",
                    409,
                )
            hidden.update((key, known[key][0]) for key in changed)
        else:
            for key in changed:
                del hidden[key]
        if not changed:
            return {"visibility_revision": revision, "changed_count": 0}
        revision += 1
        connection.execute(
            "INSERT INTO settings(key,value) VALUES(?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (VISIBILITY_KEY, store._encode({"revision": revision, "hidden": hidden})),
        )
        return {"visibility_revision": revision, "changed_count": len(changed)}
