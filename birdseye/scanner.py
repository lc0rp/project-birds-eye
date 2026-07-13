from __future__ import annotations

import argparse
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from .db import begin_scan_run, connect, finish_scan_run, init_db, reconcile_para_locations, slugify, upsert_project, upsert_source

DEFAULT_DB = Path("data/birds-eye.sqlite")


def roots_from_env(value: str | None = None) -> list[Path]:
    raw = os.environ.get("BIRDS_EYE_ROOTS", "") if value is None else value
    if raw.strip():
        return [Path(item).expanduser() for item in raw.split(os.pathsep) if item.strip()]
    return [Path("~/dev").expanduser(), Path("~/work").expanduser()]


DEFAULT_ROOTS = roots_from_env()
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "Library",
    "Applications",
    "dist",
    "build",
    ".next",
    ".turbo",
    "symphony-workspaces",
    "3-Resources",
    "4-Archive",
}
MANIFESTS = {
    "README.md",
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "Package.swift",
    "AGENTS.md",
}


def run_git(path: Path, args: list[str]) -> str:
    try:
        return subprocess.check_output(["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return ""


def remote_to_github(remote: str) -> str:
    if remote.startswith("git@github.com:"):
        return "https://github.com/" + remote.split(":", 1)[1].removesuffix(".git")
    if remote.startswith("https://github.com/"):
        return remote.removesuffix(".git")
    return ""


def is_project_dir(path: Path) -> bool:
    if (path / ".git").exists():
        return True
    try:
        names = {entry.name for entry in path.iterdir() if entry.is_file()}
    except OSError:
        return False
    return bool(names & MANIFESTS)


def discover_projects(roots: list[Path], max_depth: int = 2) -> list[Path]:
    projects: dict[str, Path] = {}
    for root in roots:
        root = root.expanduser()
        if not root.exists():
            continue
        stack = [(root, 0)]
        while stack:
            path, depth = stack.pop()
            if path.name in SKIP_DIRS:
                continue
            if path != root and is_project_dir(path):
                projects[str(path.resolve())] = path.resolve()
                continue
            if depth >= max_depth:
                continue
            try:
                children = sorted((child for child in path.iterdir() if child.is_dir()), key=lambda item: item.name.lower(), reverse=True)
            except OSError:
                continue
            for child in children:
                if child.name not in SKIP_DIRS and not child.name.startswith("."):
                    stack.append((child, depth + 1))
    return sorted(projects.values(), key=lambda item: str(item).lower())


def file_activity(path: Path) -> tuple[int | None, int]:
    newest = 0
    file_count = 0
    for current, dirs, files in os.walk(path):
        dirs[:] = [item for item in dirs if item not in SKIP_DIRS and not item.startswith(".")]
        for filename in files[:200]:
            try:
                stat = (Path(current) / filename).stat()
            except OSError:
                continue
            newest = max(newest, int(stat.st_mtime))
            file_count += 1
        if file_count > 800:
            break
    return (newest or None, file_count)


def git_signals(path: Path) -> dict[str, Any]:
    if not (path / ".git").exists():
        return {}
    status = run_git(path, ["status", "--short"])
    branch = run_git(path, ["branch", "--show-current"])
    remote = run_git(path, ["config", "--get", "remote.origin.url"])
    last_commit = run_git(path, ["log", "-1", "--format=%ct"])
    ahead_behind = run_git(path, ["rev-list", "--left-right", "--count", "HEAD...@{upstream}"])
    ahead = behind = 0
    if ahead_behind:
        parts = ahead_behind.split()
        if len(parts) == 2:
            ahead, behind = int(parts[0]), int(parts[1])
    return {
        "branch": branch,
        "remote": remote,
        "github": remote_to_github(remote),
        "dirty_files": len([line for line in status.splitlines() if line.strip()]),
        "last_commit_at": int(last_commit) if last_commit.isdigit() else None,
        "ahead": ahead,
        "behind": behind,
    }


def derive_status(git: dict[str, Any], newest_file: int | None) -> tuple[str, int, str, int | None]:
    stamp = int(time.time())
    last_signal = max([value for value in [git.get("last_commit_at"), newest_file] if value] or [0]) or None
    age_days = 999 if not last_signal else max(0, (stamp - last_signal) // 86400)
    dirty = int(git.get("dirty_files") or 0)
    ahead = int(git.get("ahead") or 0)
    behind = int(git.get("behind") or 0)
    if dirty:
        return "active", max(40, 85 - min(dirty, 25)), f"{dirty} uncommitted file(s)", last_signal
    if ahead:
        return "review", 74, f"{ahead} commit(s) ahead of upstream", last_signal
    if age_days <= 7:
        return "active", 88, "recent commit or file activity", last_signal
    if behind > 10:
        return "tracking", 52, f"{behind} commit(s) behind upstream", last_signal
    if age_days <= 45:
        return "tracking", 68, f"last signal {age_days} day(s) ago", last_signal
    return "dormant", 35, "no recent local signal", last_signal


def scan_path(path: Path) -> dict[str, Any]:
    path = path.resolve()
    git = git_signals(path)
    newest_file, file_count = file_activity(path)
    status, score, summary, last_signal = derive_status(git, newest_file)
    sources = [
        {
            "type": "folder",
            "label": "Folder",
            "ref": str(path),
            "metadata": {"file_count_sample": file_count, "newest_file_at": newest_file},
            "signal_status": status,
            "signal_summary": summary,
            "last_seen_at": int(time.time()),
            "signals": [
                {"key": "path", "value": str(path)},
                {"key": "file_count_sample", "value": file_count},
                {"key": "newest_file_at", "value": newest_file},
            ],
        }
    ]
    if git:
        sources[0]["signals"].extend(
            [
                {"key": "branch", "value": git.get("branch")},
                {"key": "dirty_files", "value": git.get("dirty_files"), "severity": "warn" if git.get("dirty_files") else "info"},
                {"key": "ahead", "value": git.get("ahead"), "severity": "warn" if git.get("ahead") else "info"},
                {"key": "behind", "value": git.get("behind")},
                {"key": "last_commit_at", "value": git.get("last_commit_at")},
            ]
        )
        if git.get("github"):
            sources.append(
                {
                    "type": "github",
                    "label": "GitHub",
                    "ref": git["github"],
                    "metadata": {"remote": git.get("remote"), "branch": git.get("branch")},
                    "signal_status": status,
                    "signal_summary": summary,
                    "last_seen_at": int(time.time()),
                    "signals": [
                        {"key": "remote", "value": git.get("remote")},
                        {"key": "branch", "value": git.get("branch")},
                    ],
                }
            )
    return {
        "name": path.name,
        "slug": slugify(str(path).replace(str(Path.home()), "~")),
        "derived_status": status,
        "status": status,
        "health_score": score,
        "summary": summary,
        "last_signal_at": last_signal,
        "sources": sources,
    }


def scan_roots(db_path: Path = DEFAULT_DB, roots: list[Path] | None = None) -> dict[str, Any]:
    roots = roots or DEFAULT_ROOTS
    conn = connect(db_path)
    init_db(conn)
    root_strings = [str(root.expanduser()) for root in roots]
    scan_id = begin_scan_run(conn, root_strings)
    try:
        discovered = discover_projects(roots)
        for path in discovered:
            project = scan_path(path)
            project_id = upsert_project(conn, project)
            for source in project["sources"]:
                upsert_source(conn, project_id, source)
        reconcile_para_locations(conn)
        conn.commit()
        finish_scan_run(conn, scan_id, "success", len(discovered))
        return {"roots": root_strings, "project_count": len(discovered), "scan_id": scan_id}
    except Exception as exc:
        finish_scan_run(conn, scan_id, "failed", 0, {"error": str(exc)})
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan local project roots into Birds Eye.")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--root", action="append", default=[])
    args = parser.parse_args()
    roots = [Path(item).expanduser() for item in args.root] or DEFAULT_ROOTS
    result = scan_roots(Path(args.db), roots)
    print(f"scanned {result['project_count']} projects from {', '.join(result['roots'])}")


if __name__ == "__main__":
    main()
