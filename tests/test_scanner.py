import os
import tempfile
import unittest
from pathlib import Path

from birdseye.db import add_comment, archive_project, connect, get_project, init_db, mark_project_as_resource, patch_project, reconcile_para_locations, stats, upsert_project, upsert_source
from birdseye.scanner import derive_status, discover_projects, remote_to_github, roots_from_env, scan_path


class ScannerTests(unittest.TestCase):
    def test_roots_from_env_uses_platform_path_separator(self):
        roots = roots_from_env(f"~/projects{os.pathsep}/srv/work")
        self.assertEqual(roots[0], Path("~/projects").expanduser())
        self.assertEqual(roots[1], Path("/srv/work"))

    def test_remote_to_github_supports_ssh_and_https(self):
        self.assertEqual(remote_to_github("git@github.com:owner/repo.git"), "https://github.com/owner/repo")
        self.assertEqual(remote_to_github("https://github.com/owner/repo.git"), "https://github.com/owner/repo")

    def test_discover_projects_finds_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "example"
            project.mkdir()
            (project / "README.md").write_text("# Example\n")
            self.assertEqual(discover_projects([root]), [project.resolve()])

    def test_scan_path_returns_folder_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "example"
            project.mkdir()
            (project / "README.md").write_text("# Example\n")
            payload = scan_path(project)
            self.assertEqual(payload["name"], "example")
            self.assertEqual(payload["sources"][0]["type"], "folder")

    def test_derive_status_prefers_dirty_work(self):
        status, score, summary, _ = derive_status({"dirty_files": 2}, None)
        self.assertEqual(status, "active")
        self.assertGreater(score, 40)
        self.assertIn("uncommitted", summary)

    def test_manual_update_and_comment_add_manual_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "birds-eye.sqlite")
            init_db(conn)
            project_id = upsert_project(conn, {"name": "Example", "slug": "example", "status": "active"})
            conn.commit()

            patch_project(conn, project_id, {"status": "blocked", "summary": "Waiting on review"})
            add_comment(conn, project_id, "Blocked until the review finishes.")

            project = get_project(conn, project_id)
            self.assertEqual(project["status"], "blocked")
            self.assertEqual(len(project["comments"]), 1)
            self.assertIn("manual", {source["type"] for source in project["sources"]})

    def test_stats_include_last_scan_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "birds-eye.sqlite")
            init_db(conn)
            self.assertIn("last_scan", stats(conn))

    def test_archive_project_moves_to_sibling_para_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_path = root / "example"
            project_path.mkdir()
            (project_path / "README.md").write_text("# Example\n")
            conn = connect(root / "birds-eye.sqlite")
            init_db(conn)
            project_id = upsert_project(conn, {"name": "Example", "slug": "example", "status": "active"})
            upsert_source(
                conn,
                project_id,
                {
                    "type": "folder",
                    "label": "Folder",
                    "ref": str(project_path),
                    "signal_status": "active",
                    "signal_summary": "test project",
                },
            )
            conn.commit()

            project = archive_project(conn, project_id, "No longer active.")
            archived_path = (root / "4-Archive" / "example").resolve()

            self.assertFalse(project_path.exists())
            self.assertTrue(archived_path.exists())
            self.assertTrue((archived_path / "BIRDS_EYE_STATUS.md").exists())
            note = (archived_path / "BIRDS_EYE_STATUS.md").read_text()
            self.assertIn("Status: Archived", note)
            self.assertIn("Reason: No longer active.", note)
            self.assertIn("Archived by Birds Eye.", note)
            self.assertEqual(project["status"], "archived")
            folder_sources = [source for source in project["sources"] if source["type"] == "folder"]
            self.assertEqual(folder_sources[0]["ref"], str(archived_path))

    def test_mark_project_as_resource_moves_and_removes_from_birds_eye(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_path = root / "example"
            project_path.mkdir()
            (project_path / "README.md").write_text("# Example\n")
            conn = connect(root / "birds-eye.sqlite")
            init_db(conn)
            project_id = upsert_project(conn, {"name": "Example", "slug": "example", "status": "active"})
            upsert_source(
                conn,
                project_id,
                {
                    "type": "folder",
                    "label": "Folder",
                    "ref": str(project_path),
                    "signal_status": "active",
                    "signal_summary": "test project",
                },
            )
            conn.commit()

            result = mark_project_as_resource(conn, project_id)
            resource_path = (root / "3-Resources" / "example").resolve()

            self.assertEqual(result["resource_path"], str(resource_path))
            self.assertFalse(project_path.exists())
            self.assertTrue(resource_path.exists())
            self.assertTrue((resource_path / "BIRDS_EYE_STATUS.md").exists())
            note = (resource_path / "BIRDS_EYE_STATUS.md").read_text()
            self.assertIn("Status: Resource", note)
            self.assertIn("Moved to resources by Birds Eye.", note)
            self.assertIsNone(get_project(conn, project_id))

    def test_discover_projects_skips_para_resource_and_archive_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active = root / "active-project"
            resource = root / "3-Resources" / "resource-project"
            archived = root / "4-Archive" / "archived-project"
            for path in (active, resource, archived):
                path.mkdir(parents=True)
                (path / "README.md").write_text("# Example\n")

            self.assertEqual(discover_projects([root], max_depth=3), [active.resolve()])

    def test_reconcile_para_locations_removes_resource_and_archived_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive_path = (root / "4-Archive" / "archived-project").resolve()
            resource_path = (root / "3-Resources" / "resource-project").resolve()
            archive_path.mkdir(parents=True)
            resource_path.mkdir(parents=True)
            conn = connect(root / "birds-eye.sqlite")
            init_db(conn)
            archived_id = upsert_project(conn, {"name": "Archived", "slug": "archived", "status": "archived"})
            duplicate_id = upsert_project(conn, {"name": "Archived", "slug": "archived-duplicate", "status": "active"})
            resource_id = upsert_project(conn, {"name": "Resource", "slug": "resource", "status": "active"})
            for project_id, path in ((archived_id, archive_path), (duplicate_id, archive_path), (resource_id, resource_path)):
                upsert_source(
                    conn,
                    project_id,
                    {
                        "type": "folder",
                        "label": "Folder",
                        "ref": str(path),
                        "signal_status": "active",
                        "signal_summary": "test project",
                    },
                )
            conn.commit()

            result = reconcile_para_locations(conn)

            self.assertEqual(result["removed_duplicates"], 1)
            self.assertEqual(result["removed_resources"], 1)
            self.assertIsNotNone(get_project(conn, archived_id))
            self.assertIsNone(get_project(conn, duplicate_id))
            self.assertIsNone(get_project(conn, resource_id))


if __name__ == "__main__":
    unittest.main()
