"""owner_review.py against a throwaway checkout, a bare remote and a board made by the real lattice command."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import lattice_review as lr
import merge_approved as ma
import owner_review as orv

LATTICE = shutil.which("lattice")
TOOL = Path(__file__).resolve().with_name("owner_review.py")
NO_TERMINAL = "owner_review: no terminal to answer on; nothing was written. Run it yourself at a terminal.\n"


@unittest.skipUnless(LATTICE, "lattice is not installed")
class OwnerReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name, "home")
        home.mkdir()
        (home / ".gitconfig").write_text("[user]\n\tname = Owner\n\temail = owner@example.com\n")
        patch = {"HOME": str(home), "LATTICE_NO_UPDATE_CHECK": "1"}
        saved = {key: os.environ.get(key) for key in list(patch) + ["LATTICE_ROOT"]}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        os.environ.update(patch)
        os.environ.pop("LATTICE_ROOT", None)
        self.origin = Path(self.tmp.name, "origin.git")
        self.repo = Path(self.tmp.name, "repo")
        self.run_in(self.tmp.name, "git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.run_in(self.tmp.name, "git", "init", "-q", "-b", "main", str(self.repo))
        (self.repo / ".gitignore").write_text(".lattice/\n")
        self.commit("a", "init")
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "-u", "origin", "main")
        self.lattice("init", "--path", ".", "--project-code", "T", "--project-name", "t", "--preset", "linear",
                     "--workflow", "classic", "--review-mode", "inline", "--plan-review-mode", "inline",
                     "--plan-approval", "human", "--done-display", "all", "--no-seed", "--no-setup-claude",
                     "--no-setup-agents", "--description", "test board")
        self.lattice("create", "first task")
        self.git("checkout", "-q", "-b", "feature/T-1-first")
        self.head = self.commit("one", "feat: one\n\nTask: T-1")
        self.git("checkout", "-q", "main")
        self.lattice("branch-link", "T-1", "feature/T-1-first")
        for status in ("todo", "in_progress", "in_review"):
            self.lattice("status", "T-1", status, "--no-auto-review")
        self.board = orv.Board(self.repo, self.repo, "main", LATTICE, "human:owner")
        self.said = []

    def run_in(self, cwd, *command):
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, "%s: %s" % (" ".join(command), done.stdout + done.stderr))
        return done.stdout.strip()

    def git(self, *args):
        return self.run_in(self.repo, "git", *args)

    def lattice(self, *args):
        return self.run_in(self.repo, LATTICE, *args, "--actor", "human:owner")

    def commit(self, name, message):
        (self.repo / name).write_text(name + "\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def answers(self, *given):
        left = list(given)

        def ask(prompt):
            self.said.append(prompt)
            if not left:
                raise EOFError
            return left.pop(0)
        return ask

    def approve(self, *answers):
        return orv.approve(self.board, ["T-1"], ask=self.answers(*answers), say=self.said.append)

    def refused_without_a_terminal(self, *args):
        done = subprocess.run([sys.executable, str(TOOL), *args, "--repo", str(self.repo), "--board", str(self.repo),
                               "--actor", "human:owner"], input="y\n" * 3, capture_output=True, text=True,
                              timeout=60, start_new_session=True)
        self.assertEqual((done.returncode, done.stderr), (1, NO_TERMINAL), done.stdout)

    def validation_notes(self):
        return [c for c in self.board.comments("T-1") if c.get("role") == "validation"]

    def blocked(self):
        return lr.review_block(self.repo, lr.find_task(self.repo, "T-1"), "main", self.board.comments("T-1"))

    def status(self):
        return lr.find_task(self.repo, "T-1")["status"]

    def merge(self):
        return ma.merge_approved(self.repo, self.repo, "main", ["T-1"], ["true"], self.board.comments, say=self.said.append)

    def test_a_yes_is_recorded_against_the_exact_commit_and_lets_the_task_merge_and_close(self):
        self.assertEqual(self.approve("y"), ["T-1"])
        self.assertTrue(any(self.head in line and "first task" in line for line in self.said), self.said)
        review = lr.latest_review(self.board.comments("T-1"))
        self.assertEqual((review["author"], lr.review_decision(review["body"])), ("human:owner", "approved"))
        self.assertEqual(lr.reviewed_revision(review["body"])[1], self.head)
        self.assertTrue(review["body"].startswith("Owner approved (terminal, "))
        self.assertIsNone(self.blocked())
        self.assertEqual(self.approve("y"), ["T-1"])
        self.assertTrue(any(line.startswith("    an approval is already recorded: by human:owner at") for line in self.said))
        self.assertIn("T-1: approved at %s (the recorded approval covers it)" % self.head[:12], self.said)
        self.assertEqual(len([c for c in self.board.comments("T-1") if c.get("role") == "review"]), 1)
        self.assertEqual(self.approve("n"), [])
        self.merge()
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), ["T-1"])
        self.assertEqual(self.status(), "done")
        self.assertEqual(orv.summary(self.board, ["T-1"], say=self.said.append), [])

    def test_d_lists_the_commits_and_files_before_the_answer(self):
        self.assertEqual(self.approve("d", "y"), ["T-1"])
        self.assertTrue(any("feat: one" in line for line in self.said), self.said)
        self.assertTrue(any("1 file changed" in line for line in self.said), self.said)

    def test_a_branch_that_holds_another_task_of_the_batch_says_so(self):
        self.lattice("create", "second task")
        self.git("checkout", "-q", "-b", "feature/T-2-second", "feature/T-1-first")
        self.commit("two", "feat: two\n\nTask: T-2")
        self.git("checkout", "-q", "main")
        self.lattice("branch-link", "T-2", "feature/T-2-second")
        answers = iter(["n", "y"])
        orv.approve(self.board, ["T-1", "T-2"], ask=lambda prompt: next(answers), say=self.said.append)
        self.assertIn("    its branch also holds the work of 1 other task(s): T-1", self.said)
        self.assertIn("    not approved themselves: T-1; this task is not merged until they are", self.said)

    def test_a_task_outside_the_run_is_named_when_a_branch_carries_its_work(self):
        self.lattice("create", "second task")
        self.git("checkout", "-q", "-b", "feature/T-2-second", "feature/T-1-first")
        self.commit("two", "feat: two\n\nTask: T-2")
        self.git("checkout", "-q", "main")
        self.lattice("branch-link", "T-2", "feature/T-2-second")
        answers = iter(["y"])
        approved = orv.approve(self.board, ["T-2"], ask=lambda prompt: next(answers), say=self.said.append)
        self.assertEqual(approved, ["T-2"])
        self.assertIn("    its branch also holds the work of 1 other task(s): T-1", self.said)
        self.assertIn("    not approved themselves: T-1; this task is not merged until they are", self.said)

    def test_a_no_or_no_answer_records_nothing(self):
        self.assertEqual(self.approve("n"), [])
        self.assertEqual(self.approve(), [])
        self.assertIsNone(lr.latest_review(self.board.comments("T-1")))
        with self.assertRaisesRegex(ma.Stop, "not approved for merge"):
            self.merge()

    def test_a_commit_after_the_yes_needs_a_new_yes(self):
        self.approve("y")
        self.git("checkout", "-q", "feature/T-1-first")
        later = self.commit("late", "feat: late\n\nTask: T-1")
        self.git("checkout", "-q", "main")
        self.assertIn("commits arrived after your review", self.blocked())
        self.assertEqual(self.approve("y"), ["T-1"])
        self.assertEqual(lr.reviewed_revision(lr.latest_review(self.board.comments("T-1"))["body"])[1], later)

    def test_an_open_thread_is_shown_and_blocks_the_yes_until_it_is_resolved(self):
        self.lattice("comment", "T-1", "%sone, line 1 (new) at %s\n> one\nrename this" % (lr.THREAD, self.head[:12]))
        self.assertEqual(self.approve("n"), [])
        self.assertIn("T-1: not approved, 1 thread(s) still open", self.said)
        self.assertTrue(any("rename this" in line for line in self.said))
        self.assertEqual(self.approve("y", "y"), ["T-1"])
        self.assertIsNone(self.blocked())

    def test_a_task_that_is_not_in_review_is_named_and_the_rest_still_close(self):
        self.lattice("create", "second task")
        self.lattice("status", "T-2", "todo", "--no-auto-review")
        self.lattice("status", "T-2", "in_progress", "--no-auto-review")
        self.approve("y")
        self.merge()
        self.assertEqual(orv.close(self.board, ["T-2", "T-1"], ask=self.answers(), say=self.said.append), ["T-1"])
        self.assertIn("T-2: left open: it is in_progress, and only a task in review can be marked done", self.said)

    def test_a_task_with_a_criterion_closes_only_once_it_has_evidence(self):
        self.lattice("criterion", "add", "T-1", "The checks pass on the integration branch after the merge.")
        self.approve("y")
        orv.evidence(self.board, ["T-1:AC-1"], "Met: too early.", ask=self.answers(), say=self.said.append)
        self.assertIn("T-1 AC-1: not recorded, the task is not in origin/main yet", self.said)
        self.merge()
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), [])
        self.assertTrue(any("left open: no evidence is recorded yet for AC-1" in line for line in self.said), self.said)
        self.assertEqual(orv.summary(self.board, ["T-1"], say=self.said.append), ["T-1"])
        orv.evidence(self.board, ["T-1:AC-1"], "Met: the checks passed on main.", ask=self.answers("y"), say=self.said.append)
        orv.evidence(self.board, ["T-1:AC-1"], "Met: the checks passed on main.", ask=self.answers(), say=self.said.append)
        self.assertIn("T-1 AC-1: already has evidence", self.said)
        self.assertEqual(len(self.validation_notes()), 1)
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), ["T-1"])
        self.assertEqual(self.status(), "done")

    def test_evidence_is_recorded_again_after_not_met_or_a_revision(self):
        self.lattice("criterion", "add", "T-1", "The page loads in one client.")
        self.approve("y")
        self.merge()
        self.run_in(self.repo, LATTICE, "comment", "T-1", "Not met: it has not run.", "--role", "validation",
                    "--criterion", "AC-1", "--actor", "agent:x")

        def record(*answers):
            orv.evidence(self.board, ["T-1:AC-1"], "Met: it ran.", ask=self.answers(*answers), say=self.said.append)
        record("y")
        self.assertIn("    T-1 AC-1 (not met): The page loads in one client.", self.said)
        record()
        self.assertEqual(self.said[-1], "T-1 AC-1: already has evidence")
        self.assertEqual(len(self.validation_notes()), 2)
        text = "The page loads in both clients."
        self.lattice("criterion", "edit", "T-1", "AC-1", text, "--reason", "both clients are in use")
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), [])
        self.assertIn('AC-1 was revised; it now reads: "%s"' % text, self.said[-1])
        self.said.clear()
        record("y")
        self.assertLess(self.said.index("    T-1 AC-1 (revised): " + text),
                        self.said.index("    Record it as human:owner on T-1 AC-1? [y/N] "))
        self.assertEqual(len(self.validation_notes()), 3)
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), ["T-1"])

    def during_the_question(self, *commands):
        """An ask that runs board commands, as another session would, before the owner's y."""
        def ask(prompt):
            self.said.append(prompt)
            for command in commands:
                self.lattice(*command)
            return "y"
        return ask

    def test_a_criterion_revised_during_the_evidence_question_gets_no_note(self):
        self.lattice("criterion", "add", "T-1", "The page loads in one client.")
        self.lattice("criterion", "add", "T-1", "It is installed.")
        self.approve("y")
        self.merge()
        revise = self.during_the_question(("criterion", "edit", "T-1", "AC-1", "The page loads in both clients.", "--reason", "both are in use"))
        orv.evidence(self.board, ["T-1:AC-1", "T-1:AC-2"], "Met: it ran.", ask=revise, say=self.said.append)
        self.assertEqual([c["criterion_ids"] for c in self.validation_notes()], [["AC-2"]])
        self.assertIn("T-1 AC-1: not recorded, it changed while you were answering; run evidence again", self.said)
        self.assertEqual(orv.close(self.board, ["T-1"], ask=self.answers(), say=self.said.append), [])
        self.assertEqual(self.status(), "in_review")

    def test_a_task_changed_during_the_close_question_stays_open_with_its_flag(self):
        self.lattice("criterion", "add", "T-1", "The page loads in one client.")
        self.approve("y")
        self.merge()
        orv.evidence(self.board, ["T-1:AC-1"], "Met: it ran.", ask=self.answers("y"), say=self.said.append)
        self.lattice("needs-human", "T-1", "Need: decide the name")
        for changes in (
                [("needs-human", "T-1", "--clear"), ("needs-human", "T-1", "Need: decide the colour")],
                [("criterion", "edit", "T-1", "AC-1", "The page loads in both clients.", "--reason", "both are in use")]):
            with self.subTest(changes=changes):
                self.assertEqual(orv.close(self.board, ["T-1"], ask=self.during_the_question(*changes), say=self.said.append), [])
                self.assertEqual(self.said[-1], "T-1: left open: it changed while you were answering; run close again")
                self.assertEqual(self.status(), "in_review")
                self.assertEqual(lr.find_task(self.repo, "T-1")["needs_human"]["reason"], "Need: decide the colour")

    def test_evidence_asks_once_naming_the_task_criterion_and_actor_before_it_records(self):
        self.lattice("criterion", "add", "T-1", "The checks pass on the integration branch after the merge.")
        self.lattice("criterion", "add", "T-1", "It is installed.")
        self.approve("y")
        self.merge()
        pairs = ["T-1:AC-1", "T-1:AC-2"]
        orv.evidence(self.board, pairs, "Met: the checks passed on main.", ask=self.answers("n"), say=self.said.append)
        self.assertEqual(self.said[-2:], ["    Record it as human:owner on T-1 AC-1, T-1 AC-2? [y/N] ", "no evidence recorded"])
        self.assertEqual(self.validation_notes(), [])
        orv.evidence(self.board, pairs, "Met: the checks passed on main.", ask=self.answers("y"), say=self.said.append)
        self.assertEqual(len(self.validation_notes()), 2)
        self.assertEqual(len([line for line in self.said if line.startswith("    Record it as")]), 2)

    def test_without_a_terminal_piped_answers_count_for_nothing_and_nothing_is_written(self):
        self.lattice("criterion", "add", "T-1", "The checks pass on the integration branch after the merge.")
        self.refused_without_a_terminal("approve", "T-1")
        self.assertIsNone(lr.latest_review(self.board.comments("T-1")))
        self.approve("y")
        self.merge()
        self.refused_without_a_terminal("evidence", "--note", "Met: piped in.", "T-1:AC-1")
        self.assertEqual(self.validation_notes(), [])
        orv.evidence(self.board, ["T-1:AC-1"], "Met: the checks passed on main.", ask=self.answers("y"), say=self.said.append)
        self.refused_without_a_terminal("close", "T-1")
        self.assertEqual(self.status(), "in_review")

    def test_a_task_whose_flag_still_asks_something_closes_only_when_the_owner_clears_it(self):
        self.run_in(self.repo, LATTICE, "needs-human", "T-1", "Need: decide the name", "--actor", "agent:x")
        self.approve("y")
        self.merge()
        answers = iter(["n", "y"])
        for expected in ([], ["T-1"]):
            self.assertEqual(orv.close(self.board, ["T-1"], ask=lambda prompt: next(answers), say=self.said.append), expected)
        self.assertTrue(any("its flag still asks: Need: decide the name" in line for line in self.said), self.said)
        self.assertIn("T-1: left open: its flag is not cleared", self.said)
        self.assertEqual(self.status(), "done")
        self.assertFalse(lr.find_task(self.repo, "T-1").get("needs_human"))


if __name__ == "__main__":
    unittest.main()
