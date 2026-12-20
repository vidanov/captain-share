"""Folder libraries (ADR 019): sharing into a shared folder without Git."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from captain_share import cli
from captain_share import config as c
from captain_share import folders as fl
from captain_share import repositories as r
from tests.test_sharing import cleanup


class FolderLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.env = patch.dict(os.environ, {"CAPTAIN_SHARE_HOME": str(self.base / "global")})
        self.env.start()
        self.repo = self.base / "project"
        self.repo.mkdir()
        self.team = self.base / "OneDrive" / "team-workspace" / "agents" / "library"
        self.team.mkdir(parents=True)
        self.me("Ana Manager", "ana@example.com")
        planned = fl.create_plan(self.team, "team")
        self.assertTrue(planned["can_apply"], planned["errors"])
        fl.create_apply(planned)
        c.add_source(self.repo, "team", self.team, layout="flat")

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def me(self, name, email=""):
        fl.set_identity(name, email)

    def skill(self, text="Write short."):
        p = self.repo / ".claude/skills/brief"
        p.mkdir(parents=True, exist_ok=True)
        (p / "SKILL.md").write_text(
            "---\nname: brief\ndescription: Write a brief\n---\n" + text, encoding="utf-8"
        )
        return p

    def share(self, note="v", **kw):
        planned = r.share_plan(self.repo, "team", "skills", "brief", ".claude/skills/brief", **kw)
        if not planned["can_apply"]:
            return planned
        return r.share_apply(planned, note)

    def test_create_marks_the_folder_and_refuses_twice(self):
        info = json.loads((self.team / ".captain-library/library.json").read_text())
        self.assertEqual(info["kind"], "folder")
        self.assertEqual(info["maintainers"], ["Ana Manager <ana@example.com>"])
        again = fl.create_plan(self.team, "team")
        self.assertFalse(again["can_apply"])
        self.assertIn("already a folder library", again["errors"][0])

    def test_share_records_versions_and_keeps_the_old_one(self):
        self.skill()
        first = self.share("first")
        self.assertEqual(
            (first["version"], first["landed_on"], first["commit"]), (1, "folder", None)
        )
        self.assertEqual(
            (self.team / "skills/brief/SKILL.md").read_text().splitlines()[-1], "Write short."
        )
        self.skill("Write shorter.")
        second = self.share("second")
        self.assertEqual(second["version"], 2)
        rec = fl.history(self.team, "skills", "brief")
        self.assertEqual([h["note"] for h in rec["history"]], ["second", "first"])
        self.assertEqual(rec["owner"], "Ana Manager <ana@example.com>")
        self.assertEqual(rec["kept_versions"], ["v1"])
        kept = self.team / ".captain-library/versions/skills/brief/v1/brief/SKILL.md"
        self.assertTrue(kept.read_text().endswith("Write short."))
        unchanged = r.share_plan(self.repo, "team", "skills", "brief", ".claude/skills/brief")
        self.assertFalse(unchanged["can_apply"])

    def test_only_owner_or_maintainer_shares_a_new_version(self):
        self.skill()
        self.share("first")
        self.me("Bo Colleague")
        self.skill("Changed by Bo.")
        planned = self.share("try")
        self.assertFalse(planned["can_apply"])
        self.assertTrue(any("belongs to Ana Manager" in x for x in planned["errors"]))

    def test_changed_library_copy_or_sync_conflict_blocks(self):
        self.skill()
        self.share("first")
        library_copy = self.team / "skills/brief/SKILL.md"
        library_copy.write_text(library_copy.read_text() + "\nEdited in the folder.")
        self.skill("Next.")
        planned = self.share("next")
        self.assertTrue(any("differs from its record" in x for x in planned["errors"]))
        # Back to the recorded content, but a sync client left a conflict copy.
        library_copy.write_text(library_copy.read_text().replace("\nEdited in the folder.", ""))
        (self.team / "skills/brief-DESKTOP-4F2K").mkdir()
        planned = self.share("next")
        self.assertTrue(any("conflict copies" in x for x in planned["errors"]))
        # A real asset with a similar name is not a conflict copy.
        (self.team / "skills/brief-DESKTOP-4F2K").rmdir()
        (self.team / "skills/brief-notes").mkdir()
        self.assertTrue(self.share("next")["version"] == 2)

    def test_unrecorded_asset_in_the_folder_blocks(self):
        (self.team / "skills/brief").mkdir(parents=True)
        (self.team / "skills/brief/SKILL.md").write_text("dropped in by hand")
        self.skill()
        planned = self.share("first")
        self.assertTrue(any("has no record" in x for x in planned["errors"]))

    def test_failed_check_keeps_the_previous_version(self):
        self.skill()
        self.share("first")
        local = c.read_json(c.config_dir(self.repo) / "sharing.local.json")
        local["sources"]["team"]["check"] = [sys.executable, "-c", "raise SystemExit(3)"]
        c.atomic_json(c.config_dir(self.repo) / "sharing.local.json", local)
        self.skill("Broken.")
        planned = r.share_plan(self.repo, "team", "skills", "brief", ".claude/skills/brief")
        with self.assertRaises(c.ShareError):
            r.share_apply(planned, "broken")
        self.assertTrue((self.team / "skills/brief/SKILL.md").read_text().endswith("Write short."))
        self.assertEqual(fl.history(self.team, "skills", "brief")["version"], 1)
        self.assertFalse(any((self.team / ".captain-library/locks").iterdir()))

    def test_plain_folder_still_cannot_record_a_share(self):
        plain = self.base / "plain"
        plain.mkdir()
        c.add_source(self.repo, "plain", plain, layout="flat")
        self.skill()
        planned = r.share_plan(self.repo, "plain", "skills", "brief", ".claude/skills/brief")
        self.assertFalse(planned["can_apply"])
        self.assertIn("captain-share library create", " ".join(planned["errors"]))

    def proposal_from_bo(self, text="Use bullets."):
        self.skill()
        self.share("first")
        self.me("Bo Colleague")
        self.skill("Write short.\n" + text)
        planned = r.share_plan(
            self.repo, "team", "skills", "brief", ".claude/skills/brief", mode="review"
        )
        self.assertTrue(planned["can_apply"], planned["errors"])
        sent = r.share_apply(planned, "bullets")
        self.assertEqual((sent["landed_on"], sent["waiting_for_review"]), ("proposal", True))
        return sent["proposal"]

    def test_direct_share_by_non_owner_points_to_review(self):
        self.skill()
        self.share("first")
        self.me("Bo Colleague")
        self.skill("Mine.")
        planned = self.share("try")
        self.assertIn("add --review", " ".join(planned["errors"]))

    def test_proposal_approved_by_owner_becomes_next_version(self):
        pid = self.proposal_from_bo()
        rows = r.folder_proposals(self.repo, "team", diff=True)
        self.assertEqual([x["id"] for x in rows], [pid])
        self.assertIn("+Use bullets.", rows[0]["diff"]["files"][0]["diff"])
        self.assertFalse(rows[0]["stale"])
        # Bo cannot approve his own proposal; Ana (owner and maintainer) can.
        with self.assertRaises(c.ShareError):
            r.folder_decide(self.repo, "team", "skills", "brief", pid, True)
        self.me("Ana Manager", "ana@example.com")
        done = r.folder_decide(self.repo, "team", "skills", "brief", pid, True)
        self.assertEqual((done["version"], done["proposed_by"]), (2, "Bo Colleague"))
        self.assertTrue((self.team / "skills/brief/SKILL.md").read_text().endswith("Use bullets."))
        rec = fl.history(self.team, "skills", "brief")
        self.assertEqual(rec["history"][0]["from"], "proposal")
        self.assertIn("proposed by Bo Colleague", rec["history"][0]["note"])
        self.assertEqual(rec["owner"], "Ana Manager <ana@example.com>")
        self.assertEqual(r.folder_proposals(self.repo, "team"), [])
        self.assertTrue(
            (self.team / f".captain-library/versions/skills/brief/approved/{pid}").is_dir()
        )
        self.assertEqual(rec["kept_versions"], ["v1"])

    def test_declined_proposal_is_kept_and_library_unchanged(self):
        pid = self.proposal_from_bo()
        self.me("Ana Manager", "ana@example.com")
        r.folder_decide(self.repo, "team", "skills", "brief", pid, False)
        self.assertTrue((self.team / "skills/brief/SKILL.md").read_text().endswith("Write short."))
        self.assertTrue(
            (self.team / f".captain-library/versions/skills/brief/declined/{pid}").is_dir()
        )
        self.assertEqual(fl.history(self.team, "skills", "brief")["version"], 1)

    def test_stale_or_changed_proposal_needs_care(self):
        pid = self.proposal_from_bo()
        self.me("Ana Manager", "ana@example.com")
        self.skill("Ana moved on.")
        self.share("ana v2")
        row = r.folder_proposals(self.repo, "team")[0]
        self.assertTrue(row["stale"])
        with self.assertRaises(c.ShareError) as ctx:
            r.folder_decide(self.repo, "team", "skills", "brief", pid, True)
        self.assertIn("--anyway", str(ctx.exception))
        content = self.team / f".captain-library/proposed/skills/brief/{pid}/brief/SKILL.md"
        content.write_text("tampered")
        with self.assertRaises(c.ShareError):
            r.folder_decide(self.repo, "team", "skills", "brief", pid, True, anyway=True)
        self.assertEqual(fl.history(self.team, "skills", "brief")["version"], 2)

    def test_cli_create_identity_share_and_history(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["--target", str(self.repo), *argv])
            return code, out.getvalue() + err.getvalue()

        other = self.base / "other"
        other.mkdir()
        code, out = run("library", "create", str(other), "--name", "other")
        self.assertEqual(code, 0, out)
        self.assertIn("To apply", out)
        self.assertIsNone(fl.load(other))
        self.assertEqual(run("library", "create", str(other), "--name", "other", "--apply")[0], 0)
        self.assertIsNotNone(fl.load(other))
        code, out = run("library", "identity")
        self.assertIn("Ana Manager", out)
        self.skill()
        code, out = run(
            "share", "skills", "brief", "--source", "team", "--note", "first", "--apply"
        )
        self.assertEqual(code, 0, out)
        self.assertIn("Shared brief as version 1 in team", out)
        code, out = run("library", "history", "team", "skills", "brief")
        self.assertEqual(code, 0, out)
        self.assertIn("v1", out)


if __name__ == "__main__":
    unittest.main()
