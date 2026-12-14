"""Real Git indexes and durable stop intents survive owner process exit."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / "deploy/tools"
sys.path.insert(0, str(TOOLS))
import cycle_supervisor as supervisor
import durable_file
import experimental_session_router as router
import session_drafts as drafts


class SessionDrafts(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp).resolve()
        self.enterContext(patch.dict(os.environ, {"AGPK_HOST_STATE":str(self.root/"host")}))
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.project = "demo"
        self.session = "chat-billing"
        source, token, _ = router._route_path(self.repo,self.project,self.session)
        location = self.root/"agpk-session-workspaces"/token
        self.journal, self.product = location/"journal", location/"product"
        self.route = {"version":1,"session":self.session,"source":str(source),
                      "project":self.project,"product":"billing","sourceCheckout":str(self.root/"original"),
                      "checkout":supervisor._path(self.product),"journal":supervisor._path(self.journal)}
        self.args = self.repo, self.project, self.session, self.route
        for tree in (self.product,self.journal):
            tree.mkdir(parents=True)
            self.git(tree,"init","--quiet")
            for name in ("both.txt","removed.txt"):
                (tree/name).write_bytes(b"original\n")
            self.git(tree,"add",".")
            self.git(tree,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid",
                     "-c","commit.gpgsign=false","commit","-qm","baseline")
            (tree/"both.txt").write_bytes(b"staged\n")
            self.git(tree,"add","--","both.txt")
            (tree/"both.txt").write_bytes(b"unstaged\n")
            (tree/"removed.txt").unlink()
            (tree/"untracked.bin").write_bytes(b"\0pending\xff")

    @staticmethod
    def git(path,*args):
        env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.check_output(["git","-C",str(path),*args],env=env)

    def test_stop_tracks_both_layers_deletes_and_new_bytes_in_both_repositories(self):
        old = [self.git(p,"rev-parse","HEAD") for p in (self.product,self.journal)]
        stopped = drafts.stop(*self.args)
        self.assertEqual(stopped["snapshot"],"captured")
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(drafts.stop(*self.args)["checkpoint"],stopped["checkpoint"])
        restored = drafts.restore(*self.args)
        dest = Path(restored["directory"])
        checkpoint = json.loads((dest/"manifest.json").read_bytes())
        for role,pin,tree in zip(("product","journal"),old,(self.product,self.journal)):
            self.assertEqual((dest/role/"working/both.txt").read_bytes(), b"unstaged\n")
            self.assertEqual((dest/role/"index-0/both.txt").read_bytes(), b"staged\n")
            self.assertEqual((dest/role/"working/untracked.bin").read_bytes(), b"\0pending\xff")
            rows = {entry["path"]:entry for entry in checkpoint["repositories"][role]["changes"]}
            self.assertEqual(rows["removed.txt"]["working"],{"kind":"missing"})
            self.assertEqual(self.git(tree,"rev-parse","HEAD"), pin)
            self.assertEqual(self.git(tree,"show",":both.txt"),b"staged\n")
        readback = drafts.resume(*self.args)
        self.assertTrue(readback["resumed"])
        self.assertFalse(drafts.is_paused(*self.args[:3]))
        self.assertEqual(readback["repositories"]["product"]["total"],3)

    def test_new_thread_cannot_read_stop_or_restore_work_from_another(self):
        drafts.stop(*self.args)
        other = self.repo,self.project,"chat-bridge"
        self.assertFalse(drafts.is_paused(*other))
        self.assertEqual(drafts.resume_status(*other,None)["repositories"],{})
        with self.assertRaisesRegex(ValueError,"another session"):
            drafts.resume_status(*other,self.route)
        with self.assertRaises(ValueError):
            drafts.restore(*other,None)

    def test_no_route_still_records_pause_and_new_session_can_observe_unsaved_work(self):
        current = drafts.resume_status(*self.args)
        self.assertEqual(current["phase"],"active")
        self.assertEqual(current["repositories"]["journal"]["status"],"pending")
        early = drafts.stop(*self.args[:3],None)
        self.assertEqual(early["snapshot"],"no-private-route")
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(drafts.stop(*self.args)["checkpoint"],early["checkpoint"])

    def test_abrupt_worker_exit_after_intent_preserves_work_and_retry_finishes_snapshot(self):
        script = ("import json, os, sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                  "import session_drafts as d; d._checkpoint=lambda *args:os._exit(23); "
                  "d.stop(Path(sys.argv[2]),'demo','chat-billing',json.loads(sys.argv[3]))")
        prog = subprocess.run([sys.executable,"-B","-c",script,str(TOOLS),str(self.repo),json.dumps(self.route)])
        self.assertEqual(prog.returncode,23)
        interrupted = drafts.resume_status(*self.args)
        self.assertEqual(interrupted["snapshot"],"interrupted")
        self.assertEqual(interrupted["repositories"]["journal"]["total"],3)
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(drafts.stop(*self.args)["snapshot"],"captured")

    def test_resume_before_isolation_requires_only_same_session(self):
        drafts.request_stop(*self.args[:3])
        other = self.repo, self.project, "chat-bridge"
        self.assertTrue(drafts.resume(*other,None)["resumed"])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        report = drafts.resume(*self.args[:3],None)
        self.assertTrue(report["resumed"])
        self.assertEqual(report["repositories"],{})
        self.assertFalse(drafts.is_paused(*self.args[:3]))
        drafts.stop(*self.args)
        self.assertFalse(drafts.resume(*self.args[:3],None)["resumed"])
        self.assertTrue(drafts.is_paused(*self.args[:3]))

    def test_incomplete_checkpoint_can_be_retried_without_changing_user_files(self):
        with patch.object(drafts,"MAX_BLOB",3):
            earlier = drafts.stop(*self.args)
        self.assertEqual(earlier["snapshot"],"incomplete")
        later = drafts.stop(*self.args)
        self.assertEqual(later["checkpoint"],earlier["checkpoint"])
        self.assertEqual(later["snapshot"],"captured")
        self.assertEqual((self.product/"both.txt").read_bytes(),b"unstaged\n")

    def test_lost_route_reads_receipt_and_extracts_saved_bytes_for_only_its_session(self):
        original = drafts.stop(*self.args)
        self.journal.parent.rename(self.root/"missing-original")
        args = (*self.args[:3],None)
        info = drafts.resume_status(*args)
        self.assertEqual(info["snapshot"],"captured")
        self.assertEqual(info["checkpoint"],original["checkpoint"])
        self.assertEqual(info["repositories"]["journal"]["status"],"unavailable")
        recovered = Path(drafts.restore(*args)["directory"])
        self.assertEqual((recovered/"journal/index-0/both.txt").read_bytes(), b"staged\n")
        self.assertEqual((recovered/"product/working/both.txt").read_bytes(), b"unstaged\n")
        self.assertFalse(drafts.resume(*args)["resumed"])
        with self.assertRaises(ValueError):
            drafts.restore(self.repo,self.project,"chat-bridge",None)
        self.assertFalse(self.product.exists())

    def test_rename_failure_retains_previous_durable_control_record(self):
        original = drafts.request_stop(*self.args[:3])
        with patch.object(durable_file, "durable_replace", side_effect=OSError("injected failure")):
            with self.assertRaisesRegex(OSError,"injected failure"):
                drafts.resume(*self.args[:3],None)
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(drafts.resume_status(*self.args[:3],None)["checkpoint"],original["checkpoint"])

    def test_missing_worktree_and_oversized_blob_are_not_reported_as_saved(self):
        with patch.object(drafts,"MAX_BLOB",3):
            self.assertEqual(drafts.stop(*self.args)["snapshot"],"incomplete")
        self.product.rename(self.product.with_name("moved"))
        info = drafts.resume(*self.args)
        self.assertFalse(info["resumed"])
        self.assertEqual(info["repositories"]["product"]["status"],"unavailable")
        self.assertTrue(drafts.is_paused(*self.args[:3]))


if __name__ == "__main__":
    unittest.main()
