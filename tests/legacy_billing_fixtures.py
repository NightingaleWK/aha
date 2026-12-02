"""Synthetic historical reimbursement records independent of the retired writer."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import zipfile
from collections.abc import Collection
from pathlib import Path

from aha.storage import Store

STAMP = "2026-10-27T01:00:00+00:00"


def archive_batch(
    connection: sqlite3.Connection,
    data_dir: Path,
    record_keys: Collection[str] | None = None,
    *,
    revision_count: int = 1,
    lifecycle: str = "active",
    status: str = "draft",
) -> tuple[str, tuple[Path, ...]]:
    """Place historical rows and registered ZIPs in a synthetic test data directory."""
    if record_keys is None:
        record_keys = [row[0] for row in connection.execute(
            "SELECT record_key FROM usage_records WHERE suppressed=0 ORDER BY record_key"
        )]
    facts = []
    for key in record_keys:
        fact = connection.execute(
            """SELECT r.record_key,r.version_id,r.kind,r.scope_key,r.semantic_key,
               r.day,r.model,r.pricing_model,r.project_id,v.payload_json
               FROM usage_records r JOIN usage_versions v ON v.id=r.version_id
               WHERE r.record_key=?""",
            (key,),
        ).fetchone()
        if fact is None:
            raise AssertionError(f"Unknown synthetic ledger record {key}")
        facts.append(fact)
    number = connection.execute("SELECT next_number FROM billing_sequence WHERE id=1").fetchone()[0]
    batch = f"historical-batch-{number}"
    connection.execute("UPDATE billing_sequence SET next_number=next_number+1 WHERE id=1")
    connection.execute(
        "INSERT INTO batches VALUES(?,?,?,?,?,?,?,?)",
        (batch, number, STAMP, revision_count, lifecycle, revision_count,
         STAMP if lifecycle == "voided" else None, "历史作废" if lifecycle == "voided" else None),
    )
    packages: list[Path] = []
    for revision in range(1, revision_count + 1):
        name = f"{batch}-{revision}.zip"
        path = data_dir / "packages" / name
        with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("导出信息.json", json.dumps({
                "manifest_version": 5, "batch_id": batch, "revision": revision,
                "record_keys": [row[0] for row in facts],
            }))
        packages.append(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        connection.execute(
            "INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (batch, revision, STAMP, status, STAMP, "{}", '{"purpose":"历史夹具"}',
             digest, digest, f"packages/{name}", digest, name, digest),
        )
        for key, version, kind, scope, semantic, day, model, pricing, project, payload in facts:
            member = json.dumps({
                "key": key, "kind": kind, "date": day, "model": model, "pricing_model": pricing,
            })
            frozen = json.dumps({**json.loads(payload), "record_key": key, "project_id": project})
            connection.execute(
                "INSERT INTO revision_members VALUES(?,?,?,?,?,?,?,?,?)",
                (batch, revision, key, version, kind, scope, semantic, member, frozen),
            )
            if lifecycle == "active" and revision == revision_count:
                connection.execute(
                    "INSERT INTO usage_claims VALUES(?,?,?,?,?,?,?)",
                    (key, batch, revision, kind, scope, semantic, member),
                )
        connection.execute(
            """INSERT INTO batch_events(batch_id,version,action,reason,created_at,new_status)
               VALUES(?,?,'save','历史夹具',?,?)""",
            (batch, revision, STAMP, status),
        )
    if lifecycle == "voided":
        connection.execute(
            """INSERT INTO batch_events(batch_id,version,action,reason,created_at,old_status)
               VALUES(?,?,'void','历史作废',?,?)""",
            (batch, revision_count, STAMP, status),
        )
    return batch, tuple(packages)


def archive_usage(
    store: Store,
    record_keys: Collection[str] | None = None,
    *,
    revision_count: int = 1,
    lifecycle: str = "active",
    status: str = "draft",
) -> tuple[str, tuple[Path, ...]]:
    with store._transaction():
        return archive_batch(
            store._db, store.data_dir, record_keys,
            revision_count=revision_count, lifecycle=lifecycle, status=status,
        )
