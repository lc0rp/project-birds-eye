from __future__ import annotations

import json
import shutil
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_STATUSES = [
    {"id": "intake", "label": "Intake", "tone": "neutral"},
    {"id": "active", "label": "Active", "tone": "good"},
    {"id": "tracking", "label": "Tracking", "tone": "notice"},
    {"id": "review", "label": "Review", "tone": "warn"},
    {"id": "blocked", "label": "Blocked", "tone": "bad"},
    {"id": "shipped", "label": "Shipped", "tone": "good"},
    {"id": "dormant", "label": "Dormant", "tone": "muted"},
    {"id": "archived", "label": "Archived", "tone": "muted"},
]


def now() -> int:
    return int(time.time())


def slugify(value: str) -> str:
    clean = "".join(ch.lower() if ch.isalnum() else "-" for ch in value)
    return "-".join(part for part in clean.split("-") if part) or "project"


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'intake',
            summary TEXT NOT NULL DEFAULT '',
            priority INTEGER NOT NULL DEFAULT 3,
            health_score INTEGER NOT NULL DEFAULT 50,
            derived_status TEXT NOT NULL DEFAULT 'intake',
            last_signal_at INTEGER,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            type TEXT NOT NULL,
            label TEXT NOT NULL,
            ref TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            signal_status TEXT NOT NULL DEFAULT 'unknown',
            signal_summary TEXT NOT NULL DEFAULT '',
            last_seen_at INTEGER,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            UNIQUE(project_id, type, ref)
        );

        CREATE TABLE IF NOT EXISTS signals (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
            key TEXT NOT NULL,
            value_json TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            observed_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS comments (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS history (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            field TEXT,
            old_value TEXT,
            new_value TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS scan_runs (
            id TEXT PRIMARY KEY,
            roots_json TEXT NOT NULL,
            started_at INTEGER NOT NULL,
            completed_at INTEGER,
            status TEXT NOT NULL,
            discovered_count INTEGER NOT NULL DEFAULT 0,
            error_json TEXT NOT NULL DEFAULT '{}'
        );
        """
    )
    conn.commit()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _load(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return {}


def record_history(
    conn: sqlite3.Connection,
    project_id: str,
    event_type: str,
    field: str | None = None,
    old_value: Any = None,
    new_value: Any = None,
    note: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO history (id, project_id, event_type, field, old_value, new_value, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            project_id,
            event_type,
            field,
            None if old_value is None else str(old_value),
            None if new_value is None else str(new_value),
            note,
            now(),
        ),
    )


def upsert_project(conn: sqlite3.Connection, project: dict[str, Any]) -> str:
    stamp = now()
    slug = project.get("slug") or slugify(project["name"])
    existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    project_id = existing["id"] if existing else str(uuid.uuid4())
    status = project.get("status") or project.get("derived_status") or "intake"
    derived_status = project.get("derived_status") or status
    health_score = int(project.get("health_score", 50))
    last_signal_at = project.get("last_signal_at")

    if existing:
        scanner_owned = existing["status"] in {"intake", existing["derived_status"]}
        next_status = derived_status if scanner_owned else existing["status"]
        conn.execute(
            """
            UPDATE projects
            SET name = ?, derived_status = ?, health_score = ?, last_signal_at = ?,
                updated_at = ?, status = ?
            WHERE id = ?
            """,
            (project["name"], derived_status, health_score, last_signal_at, stamp, next_status, project_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO projects
            (id, slug, name, status, summary, priority, health_score, derived_status, last_signal_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                slug,
                project["name"],
                status,
                project.get("summary", ""),
                int(project.get("priority", 3)),
                health_score,
                derived_status,
                last_signal_at,
                stamp,
                stamp,
            ),
        )
        record_history(conn, project_id, "created", note="Discovered by scanner")
    return project_id


def upsert_source(conn: sqlite3.Connection, project_id: str, source: dict[str, Any]) -> str:
    stamp = now()
    existing = conn.execute(
        "SELECT id FROM sources WHERE project_id = ? AND type = ? AND ref = ?",
        (project_id, source["type"], source["ref"]),
    ).fetchone()
    source_id = existing["id"] if existing else str(uuid.uuid4())
    values = (
        source_id,
        project_id,
        source["type"],
        source.get("label", source["type"]),
        source["ref"],
        _json(source.get("metadata", {})),
        source.get("signal_status", "unknown"),
        source.get("signal_summary", ""),
        source.get("last_seen_at", stamp),
        stamp,
        stamp,
    )
    conn.execute(
        """
        INSERT INTO sources
        (id, project_id, type, label, ref, metadata_json, signal_status, signal_summary, last_seen_at, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(project_id, type, ref) DO UPDATE SET
            label = excluded.label,
            metadata_json = excluded.metadata_json,
            signal_status = excluded.signal_status,
            signal_summary = excluded.signal_summary,
            last_seen_at = excluded.last_seen_at,
            updated_at = excluded.updated_at
        """,
        values,
    )
    conn.execute("DELETE FROM signals WHERE source_id = ?", (source_id,))
    for signal in source.get("signals", []):
        conn.execute(
            """
            INSERT INTO signals (id, source_id, key, value_json, severity, observed_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                source_id,
                signal["key"],
                _json(signal.get("value")),
                signal.get("severity", "info"),
                stamp,
            ),
        )
    return source_id


def ensure_manual_source(conn: sqlite3.Connection, project_id: str, note: str) -> None:
    upsert_source(
        conn,
        project_id,
        {
            "type": "manual",
            "label": "Manual",
            "ref": project_id,
            "metadata": {},
            "signal_status": "active",
            "signal_summary": note,
            "last_seen_at": now(),
            "signals": [{"key": "last_manual_update", "value": note}],
        },
    )


def _folder_source(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sources WHERE project_id = ? AND type = 'folder' ORDER BY created_at LIMIT 1",
        (project_id,),
    ).fetchone()


def _archive_note(project_name: str, reason: str, archived_at: datetime) -> str:
    reason_text = reason.strip() or "No reason provided."
    date_text = archived_at.strftime("%Y-%m-%d")
    timestamp = archived_at.astimezone().isoformat(timespec="seconds")
    return "\n".join(
        [
            "# Birds Eye Status",
            "",
            "Status: Archived",
            f"Date: {date_text}",
            f"Project: {project_name}",
            f"Reason: {reason_text}",
            "",
            "Archived by Birds Eye.",
            f"Recorded at: {timestamp}",
            "",
        ]
    )


def _resource_note(project_name: str, moved_at: datetime) -> str:
    date_text = moved_at.strftime("%Y-%m-%d")
    timestamp = moved_at.astimezone().isoformat(timespec="seconds")
    return "\n".join(
        [
            "# Birds Eye Status",
            "",
            "Status: Resource",
            f"Date: {date_text}",
            f"Project: {project_name}",
            "",
            "Moved to resources by Birds Eye.",
            f"Recorded at: {timestamp}",
            "",
        ]
    )


def archive_project(conn: sqlite3.Connection, project_id: str, reason: str) -> dict[str, Any] | None:
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return None
    source = _folder_source(conn, project_id)
    if not source:
        raise ValueError("project has no folder source to archive")

    original_path = Path(source["ref"]).expanduser().resolve()
    if not original_path.exists() or not original_path.is_dir():
        raise ValueError(f"folder source does not exist: {original_path}")

    archive_dir = original_path.parent / "4-Archive"
    destination = archive_dir / original_path.name
    if original_path.parent.name == "4-Archive":
        destination = original_path
        archive_dir = original_path.parent
    elif destination.exists():
        raise ValueError(f"archive destination already exists: {destination}")

    archived_at = datetime.now().astimezone()
    note_path = original_path / "BIRDS_EYE_STATUS.md"
    note_path.write_text(_archive_note(project["name"], reason, archived_at), encoding="utf-8")

    if destination != original_path:
        archive_dir.mkdir(exist_ok=True)
        shutil.move(str(original_path), str(destination))

    stamp = now()
    metadata = _load(source["metadata_json"])
    metadata.update(
        {
            "archived_from": str(original_path),
            "archive_path": str(destination),
            "archive_reason": reason.strip(),
            "archived_at": archived_at.isoformat(timespec="seconds"),
            "archive_note": str(destination / note_path.name),
        }
    )
    conn.execute(
        """
        UPDATE sources
        SET ref = ?, metadata_json = ?, signal_status = 'archived',
            signal_summary = ?, last_seen_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            str(destination),
            _json(metadata),
            f"Archived to {archive_dir.name}",
            stamp,
            stamp,
            source["id"],
        ),
    )
    conn.execute(
        """
        UPDATE projects
        SET status = 'archived', summary = ?, health_score = ?, updated_at = ?
        WHERE id = ?
        """,
        (reason.strip() or "Archived by Birds Eye", 0, stamp, project_id),
    )
    ensure_manual_source(conn, project_id, "Archived by Birds Eye")
    record_history(conn, project_id, "archived", "status", project["status"], "archived", reason.strip())
    conn.commit()
    return get_project(conn, project_id)


def mark_project_as_resource(conn: sqlite3.Connection, project_id: str) -> dict[str, Any] | None:
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return None
    source = _folder_source(conn, project_id)
    if not source:
        raise ValueError("project has no folder source to move to resources")

    original_path = Path(source["ref"]).expanduser().resolve()
    if not original_path.exists() or not original_path.is_dir():
        raise ValueError(f"folder source does not exist: {original_path}")

    resources_dir = original_path.parent / "3-Resources"
    destination = resources_dir / original_path.name
    if original_path.parent.name == "3-Resources":
        destination = original_path
        resources_dir = original_path.parent
    elif destination.exists():
        raise ValueError(f"resource destination already exists: {destination}")

    moved_at = datetime.now().astimezone()
    note_path = original_path / "BIRDS_EYE_STATUS.md"
    note_path.write_text(_resource_note(project["name"], moved_at), encoding="utf-8")

    if destination != original_path:
        resources_dir.mkdir(exist_ok=True)
        shutil.move(str(original_path), str(destination))

    record_history(conn, project_id, "moved_to_resource", "status", project["status"], "resource", str(destination))
    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    conn.commit()
    return {"id": project_id, "name": project["name"], "resource_path": str(destination)}


def begin_scan_run(conn: sqlite3.Connection, roots: list[str]) -> str:
    scan_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO scan_runs (id, roots_json, started_at, status) VALUES (?, ?, ?, ?)",
        (scan_id, _json(roots), now(), "running"),
    )
    conn.commit()
    return scan_id


def finish_scan_run(
    conn: sqlite3.Connection,
    scan_id: str,
    status: str,
    discovered_count: int,
    error: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        UPDATE scan_runs
        SET completed_at = ?, status = ?, discovered_count = ?, error_json = ?
        WHERE id = ?
        """,
        (now(), status, discovered_count, _json(error or {}), scan_id),
    )
    conn.commit()


def _path_has_part(path: str, part: str) -> bool:
    try:
        return part in Path(path).expanduser().parts
    except (OSError, RuntimeError):
        return False


def reconcile_para_locations(conn: sqlite3.Connection) -> dict[str, int]:
    removed_resources = 0
    removed_duplicates = 0
    marked_archived = 0
    folder_rows = conn.execute(
        """
        SELECT p.id AS project_id, p.status, p.created_at, s.id AS source_id, s.ref
        FROM projects p
        JOIN sources s ON s.project_id = p.id
        WHERE s.type = 'folder'
        ORDER BY p.created_at ASC
        """
    ).fetchall()

    resource_ids = {row["project_id"] for row in folder_rows if _path_has_part(row["ref"], "3-Resources")}
    for project_id in resource_ids:
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        removed_resources += 1

    archive_rows = [row for row in folder_rows if row["project_id"] not in resource_ids and _path_has_part(row["ref"], "4-Archive")]
    by_ref: dict[str, list[sqlite3.Row]] = {}
    for row in archive_rows:
        by_ref.setdefault(row["ref"], []).append(row)

    stamp = now()
    for rows in by_ref.values():
        keep = next((row for row in rows if row["status"] == "archived"), rows[0])
        for row in rows:
            if row["project_id"] == keep["project_id"]:
                continue
            conn.execute("DELETE FROM projects WHERE id = ?", (row["project_id"],))
            removed_duplicates += 1

        if keep["status"] != "archived":
            conn.execute(
                """
                UPDATE projects
                SET status = 'archived', summary = CASE WHEN summary = '' THEN 'Archived by folder location' ELSE summary END,
                    health_score = 0, updated_at = ?
                WHERE id = ?
                """,
                (stamp, keep["project_id"]),
            )
            record_history(conn, keep["project_id"], "archived", "status", keep["status"], "archived", "Detected in 4-Archive")
            marked_archived += 1
        conn.execute(
            """
            UPDATE sources
            SET signal_status = 'archived', signal_summary = 'Archived to 4-Archive', updated_at = ?
            WHERE id = ?
            """,
            (stamp, keep["source_id"]),
        )

    conn.commit()
    return {
        "removed_resources": removed_resources,
        "removed_duplicates": removed_duplicates,
        "marked_archived": marked_archived,
    }


def list_projects(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT p.*,
            COUNT(DISTINCT s.id) AS source_count,
            MAX(s.last_seen_at) AS source_seen_at,
            GROUP_CONCAT(DISTINCT s.type) AS source_types
        FROM projects p
        LEFT JOIN sources s ON s.project_id = p.id
        GROUP BY p.id
        ORDER BY
            CASE p.status
                WHEN 'blocked' THEN 0 WHEN 'review' THEN 1 WHEN 'active' THEN 2
                WHEN 'tracking' THEN 3 WHEN 'intake' THEN 4 WHEN 'shipped' THEN 5
                ELSE 6
            END,
            p.updated_at DESC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_project(conn: sqlite3.Connection, project_id: str) -> dict[str, Any] | None:
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return None
    sources = conn.execute("SELECT * FROM sources WHERE project_id = ? ORDER BY type, label", (project_id,)).fetchall()
    comments = conn.execute("SELECT * FROM comments WHERE project_id = ? ORDER BY created_at DESC", (project_id,)).fetchall()
    history = conn.execute("SELECT * FROM history WHERE project_id = ? ORDER BY created_at DESC LIMIT 80", (project_id,)).fetchall()
    source_payload = []
    for source in sources:
        signals = conn.execute("SELECT * FROM signals WHERE source_id = ? ORDER BY key", (source["id"],)).fetchall()
        item = dict(source)
        item["metadata"] = _load(item.pop("metadata_json"))
        item["signals"] = [{**dict(sig), "value": _load(sig["value_json"])} for sig in signals]
        source_payload.append(item)
    return {
        **dict(project),
        "sources": source_payload,
        "comments": [dict(row) for row in comments],
        "history": [dict(row) for row in history],
    }


def patch_project(conn: sqlite3.Connection, project_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {"status", "summary", "priority", "health_score", "name"}
    current = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not current:
        return None
    fields = [field for field in changes if field in allowed]
    if not fields:
        return get_project(conn, project_id)
    values: list[Any] = []
    assignments = []
    for field in fields:
        old = current[field]
        new = changes[field]
        assignments.append(f"{field} = ?")
        values.append(new)
        if str(old) != str(new):
            record_history(conn, project_id, "updated", field, old, new, "Manual update")
    ensure_manual_source(conn, project_id, "Manual project update")
    assignments.append("updated_at = ?")
    values.append(now())
    values.append(project_id)
    conn.execute(f"UPDATE projects SET {', '.join(assignments)} WHERE id = ?", values)
    conn.commit()
    return get_project(conn, project_id)


def add_comment(conn: sqlite3.Connection, project_id: str, body: str) -> dict[str, Any] | None:
    if not body.strip():
        return get_project(conn, project_id)
    if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
        return None
    stamp = now()
    conn.execute(
        "INSERT INTO comments (id, project_id, body, created_at) VALUES (?, ?, ?, ?)",
        (str(uuid.uuid4()), project_id, body.strip(), stamp),
    )
    ensure_manual_source(conn, project_id, "Manual comment")
    record_history(conn, project_id, "commented", note=body.strip()[:160])
    conn.commit()
    return get_project(conn, project_id)


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    status_rows = conn.execute("SELECT status, COUNT(*) AS count FROM projects GROUP BY status").fetchall()
    source_rows = conn.execute("SELECT type, COUNT(*) AS count FROM sources GROUP BY type").fetchall()
    run = conn.execute("SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT 1").fetchone()
    return {
        "statuses": DEFAULT_STATUSES,
        "status_counts": {row["status"]: row["count"] for row in status_rows},
        "source_counts": {row["type"]: row["count"] for row in source_rows},
        "project_count": conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0],
        "last_scan": dict(run) if run else None,
    }
