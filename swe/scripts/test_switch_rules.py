"""switch_rules.sh in a copy of this track, with a made-up home, /etc and sudo. Nothing real is touched."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

from test_install_isolation import PROFILE

SWE = pathlib.Path(__file__).resolve().parent.parent
FAKE_SUDO = '''#!/usr/bin/env bash
args=()
while [ "$#" -gt 0 ]; do
    case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac
done
exec "${args[@]}"
'''
FILLED = "- Never read, run, update or audit anything in ~/private.\n"
PLACEHOLDER = "- Never read, run, update or audit anything in <folders kept off limits>.\n"


class SwitchRules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.home = root / "home"
        (self.home / "projects").mkdir(parents=True)
        (self.home / ".claude").mkdir()
        self.etc = root / "etc"
        (self.etc / "claude-code").mkdir(parents=True)
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "sudo").write_text(FAKE_SUDO)
        (self.bin / "sudo").chmod(0o755)

        # A repository of its own, so the hooks folder and board context are made up too.
        self.repo = root / "repo"
        shutil.copytree(SWE, self.repo / "swe", ignore=shutil.ignore_patterns("__pycache__"))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Owner")
        self.git("config", "user.email", "owner@example.com")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.template = self.repo / "swe/user/CLAUDE.md"
        self.assertIn(PLACEHOLDER, self.template.read_text())
        self.rules = self.home / ".claude/CLAUDE.md"
        self.rules.write_text(self.template.read_text().replace(PLACEHOLDER, FILLED))
        self.hook = self.repo / ".git/hooks/pre-push"
        self.hook.write_text("old hook\n")
        self.context = self.repo / ".lattice/context.md"
        self.context.parent.mkdir()
        self.context.write_text("old context\n")
        # Committed, since apply installs only from a clean checkout.
        self.template.write_text(self.template.read_text() + "- A rule this checkout adds.\n")
        self.git("commit", "-q", "-m", "add a rule", "--", "swe/user/CLAUDE.md")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def switch(self, *args, workspace="projects", answers="y\ny\n"):
        env = dict(os.environ, HOME=str(self.home),
                   SWE_ETC=str(self.etc / "claude-code"), SWE_CODEX_ETC=str(self.etc / "codex"),
                   PATH="%s:%s" % (self.bin, os.environ["PATH"]))
        env.pop("SWE_WORKSPACE", None)
        if workspace:
            env["SWE_WORKSPACE"] = str(self.home / workspace)
        run = subprocess.run(["bash", str(self.repo / "swe/scripts/switch_rules.sh"), *args], env=env,
                             input=answers, capture_output=True, text=True, timeout=180, cwd=self.repo)
        return run.returncode, run.stdout + run.stderr

    def snapshots(self):
        store = self.home / ".config/agent-alignment/snapshots"
        return sorted(store.iterdir()) if store.exists() else []

    def test_status_writes_nothing(self):
        before = self.rules.read_text()
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertIn("would merge template changes into", out)
        self.assertIn("would update", out)
        self.assertEqual(self.snapshots(), [])
        self.assertEqual(self.rules.read_text(), before)
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists())

    def test_status_can_answer_by_exit_status_whether_apply_would_change_anything(self):
        self.assertEqual(self.switch("status", "--exit-code")[0], 3)
        self.assertEqual(self.switch("apply")[0], 0)
        code, out = self.switch("status", "--exit-code")
        self.assertEqual(code, 0, out)
        self.assertNotIn("would ", out)

    def test_every_kit_agent_and_command_is_installed_for_every_project_and_revert_takes_them_back(self):
        agents, commands = self.home / ".claude/agents", self.home / ".claude/commands"
        agents.mkdir()
        (agents / "code-reviewer.md").write_text("an older copy\n")
        (agents / "mine.md").write_text("my own agent\n")
        sources = sorted((self.repo / "swe/.claude/agents").glob("*.md")) + sorted((self.repo / "swe/.claude/commands").glob("*.md"))
        code, out = self.switch("status", "--exit-code")
        self.assertEqual(code, 3, out)
        self.assertIn("would update %s" % (agents / "code-reviewer.md"), out)
        self.assertIn("would install %s" % (commands / "swe-review.md"), out)
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        note = ("The kit's files that this names (the five protocols, CRAFT.md, ADR_TEMPLATE.md, and anything under "
                "scripts/ or tools/) are in %s, whichever project you are in; where the sandbox hides that folder, read "
                "them in .agent-alignment/swe at the top of the project's main checkout, and still name %s in any "
                "command for the "
                "owner." % (self.repo / "swe", self.repo / "swe"))
        for source in sources:
            lines = source.read_text().split("\n")
            end = lines.index("---", 1)
            expected = "\n".join(lines[:end + 1] + ["", note] + lines[end + 1:])
            with self.subTest(source=source.name):
                self.assertEqual((self.home / ".claude" / source.parent.name / source.name).read_text(), expected)
        self.assertEqual((agents / "mine.md").read_text(), "my own agent\n")
        code, out = self.switch("status", "--exit-code")
        self.assertEqual(code, 0, out)
        self.assertIn("unchanged  %d of %d kit agents and commands" % (len(sources), len(sources)), out)
        code, out = self.switch("revert")
        self.assertEqual(code, 0, out)
        self.assertEqual((agents / "code-reviewer.md").read_text(), "an older copy\n")
        self.assertFalse((commands / "swe-review.md").exists())
        self.assertEqual((agents / "mine.md").read_text(), "my own agent\n")

    def test_an_untracked_agent_or_command_file_is_not_installed(self):
        for folder in ("agents", "commands"):
            (self.repo / "swe/.claude" / folder / "planted.md").write_text("---\nname: planted\n---\nnot the kit's\n")
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertEqual([line for line in out.splitlines() if "planted.md" in line], [])
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([line for line in out.splitlines() if "planted.md" in line], [])
        for folder in ("agents", "commands"):
            self.assertFalse((self.home / ".claude" / folder / "planted.md").exists())
        self.assertTrue((self.home / ".claude/agents/debugger.md").exists())

    def test_a_staged_agent_added_or_removed_stops_apply_and_status_lists_what_is_committed(self):
        planted = self.repo / "swe/.claude/agents/planted.md"
        planted.write_text("---\nname: planted\n---\nnot the kit's\n")
        for change, undo in ((("add", str(planted)), ("reset", "-q")),
                             (("rm", "-q", "--cached", "swe/.claude/agents/debugger.md"), ("reset", "-q"))):
            with self.subTest(change=change[0]):
                self.git(*change)
                code, out = self.switch("status")
                self.assertEqual(code, 0, out)
                self.assertNotIn("planted.md", out)
                self.assertIn("would install %s" % (self.home / ".claude/agents/debugger.md"), out)
                code, out = self.switch("apply")
                self.assertEqual(code, 1, out)
                self.assertIn("has staged changes", out)
                self.assertEqual(self.snapshots(), [])
                self.git(*undo)

    def test_a_linked_board_or_context_is_refused_and_its_target_left_alone(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        target = outside / "context.md"
        new_context = self.repo / "new-context.md"
        new_context.write_text("new context\n")
        self.assertEqual(self.switch("apply", "--context", str(new_context))[0], 0)
        board, aside = self.context.parent, self.repo / "aside"
        for link in (self.context, board):
            with self.subTest(link=link.name):
                target.write_text("someone else's\n")
                link.rename(aside)
                link.symlink_to(target if link == self.context else outside)
                for args in (("apply",), ("apply", "--context", str(new_context)), ("revert",)):
                    code, out = self.switch(*args)
                    self.assertEqual(code, 1, out)
                    self.assertIn("is a link or not a plain file; nothing was", out)
                    self.assertEqual(target.read_text(), "someone else's\n")
                self.assertEqual(len(self.snapshots()), 1)
                link.unlink()
                aside.rename(link)

    def test_the_context_is_replaced_not_written_through(self):
        shared = pathlib.Path(self.tmp.name) / "shared.md"
        os.link(self.context, shared)
        new_context = self.repo / "new-context.md"
        new_context.write_text("new context\n")
        self.assertEqual(self.switch("apply", "--context", str(new_context))[0], 0)
        self.assertEqual((self.context.read_text(), shared.read_text()), ("new context\n", "old context\n"))
        shared.unlink()
        os.link(self.context, shared)
        self.assertEqual(self.switch("revert")[0], 0)
        self.assertEqual((self.context.read_text(), shared.read_text()), ("old context\n", "new context\n"))
        self.assertEqual(list(self.context.parent.iterdir()), [self.context])

    def test_a_declined_install_changes_nothing_and_is_not_an_apply_to_revert(self):
        before = self.rules.read_text()
        for answers in ("n\n", ""):
            with self.subTest(answers=answers):
                code, out = self.switch("apply", answers=answers)
                self.assertEqual(code, 1, out)
                self.assertIn("nothing was installed; %s is only a saved copy" % self.snapshots()[-1], out)
                self.assertEqual(self.rules.read_text(), before)
                self.assertFalse((self.etc / "claude-code/managed-settings.json").exists())
                self.assertIn("Revert goes back to: nothing", self.switch("status")[1])
                time.sleep(1.1)  # snapshot names have one-second resolution
        self.assertEqual(self.switch("apply")[0], 0)
        applied = self.snapshots()[-1]
        self.rules.write_text(before)
        (self.etc / "claude-code/managed-settings.json").unlink()
        time.sleep(1.1)
        self.assertEqual(self.switch("apply", answers="n\n")[0], 1)
        self.assertIn("Revert goes back to: %s" % applied, self.switch("status")[1])

    def test_an_install_that_stops_part_way_names_the_snapshot_to_go_back_to(self):
        (self.bin / "sudo").write_text(FAKE_SUDO.replace("exec ", '[[ "${args[*]}" != *fetch_allow.txt* ]] || exit 1\nexec '))
        code, out = self.switch("apply")
        self.assertEqual(code, 1, out)
        snap = self.snapshots()[0]
        self.assertIn("stopped part way", out)
        self.assertIn("switch_rules.sh revert %s" % snap.name, out)
        self.assertIn("Revert goes back to: %s" % snap, self.switch("status")[1])

    def test_a_failure_after_the_managed_install_names_the_snapshot_and_keeps_the_earlier_marker(self):
        self.assertEqual(self.switch("apply")[0], 0)
        first = self.snapshots()[0]
        time.sleep(1.1)  # snapshot names have one-second resolution
        agents = self.home / ".claude/agents"
        (agents / "debugger.md").unlink()
        agents.chmod(0o500)
        self.addCleanup(agents.chmod, 0o700)
        code, out = self.switch("apply")
        self.assertNotEqual(code, 0, out)
        self.assertIn("stopped part way", out)
        self.assertIn("switch_rules.sh revert %s\n" % self.snapshots()[1].name, out)
        self.assertIn("Revert goes back to: %s" % first, self.switch("status")[1])

    def test_a_kit_agent_renamed_after_an_install_is_replaced_and_revert_still_goes_back(self):
        agents = self.home / ".claude/agents"
        agents.mkdir()
        (agents / "code-reviewer.md").write_text("an older copy\n")
        self.assertEqual(self.switch("apply")[0], 0)
        time.sleep(1.1)  # snapshot names have one-second resolution
        self.git("mv", "swe/.claude/agents/debugger.md", "swe/.claude/agents/bug-hunter.md")
        self.git("commit", "-q", "-m", "rename an agent")
        code, out = self.switch("status")
        self.assertIn("would remove %s (the kit no longer has it)" % (agents / "debugger.md"), out)
        self.assertIn("would install %s" % (agents / "bug-hunter.md"), out)
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        self.assertFalse((agents / "debugger.md").exists())
        self.assertTrue((agents / "bug-hunter.md").exists())
        code, out = self.switch("revert")
        self.assertEqual(code, 0, out)
        self.assertEqual((agents / "code-reviewer.md").read_text(), "an older copy\n")
        self.assertFalse((agents / "debugger.md").exists())
        self.assertFalse((agents / "bug-hunter.md").exists())

    def test_a_linked_agents_folder_is_refused_before_anything_is_written(self):
        (self.home / ".claude/agents").symlink_to(self.repo / "swe/.claude/agents")
        before = (self.repo / "swe/.claude/agents/debugger.md").read_text()
        code, out = self.switch("apply")
        self.assertNotEqual(code, 0, out)
        self.assertIn("is a link; nothing was written", out)
        self.assertEqual(self.snapshots(), [])
        self.assertEqual((self.repo / "swe/.claude/agents/debugger.md").read_text(), before)

    def test_apply_installs_and_revert_puts_everything_back(self):
        before = self.rules.read_text()
        new_context = self.repo / "new-context.md"
        new_context.write_text("new context\n")
        code, out = self.switch("apply", "--context", str(new_context))
        self.assertEqual(code, 0, out)
        guard = self.etc / "claude-code/hooks/guard_outward.py"
        self.assertTrue(guard.exists(), out)
        merged = self.rules.read_text()
        self.assertIn(FILLED, merged)
        self.assertIn("- A rule this checkout adds.\n", merged)
        self.assertEqual(self.hook.read_bytes(), (self.repo / "swe/.claude/scripts/pre-push").read_bytes())
        for name in ("pre-commit", "commit-msg", "privacy_check.py"):
            self.assertEqual(self.hook.with_name(name).read_bytes(), (self.repo / "swe/.claude/scripts" / name).read_bytes())
        self.assertTrue(os.access(self.hook.with_name("pre-commit"), os.X_OK))
        self.assertEqual(self.context.read_text(), "new context\n")
        self.assertEqual(len(self.snapshots()), 1)

        code, out = self.switch("revert")
        self.assertEqual(code, 0, out)
        self.assertFalse(guard.exists(), out)
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists(), out)
        self.assertEqual(self.rules.read_text(), before)
        self.assertEqual(self.hook.read_text(), "old hook\n")
        self.assertEqual(self.context.read_text(), "old context\n")
        for name in ("tells_check.py", "pre-commit", "commit-msg", "privacy_check.py"):
            self.assertFalse((self.repo / ".git/hooks" / name).exists())

    def test_revert_after_two_applies_goes_back_to_the_start(self):
        before = self.rules.read_text()
        self.assertEqual(self.switch("apply")[0], 0)
        time.sleep(1.1)  # snapshot names have one-second resolution
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.snapshots()), 2)
        code, out = self.switch("status")
        self.assertIn("Revert goes back to: %s" % self.snapshots()[0], out)
        code, out = self.switch("revert")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.rules.read_text(), before)
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists(), out)
        self.assertEqual(self.hook.read_text(), "old hook\n")
        code, out = self.switch("revert")
        self.assertNotEqual(code, 0)
        self.assertIn("nothing to revert", out)
        self.assertEqual(self.rules.read_text(), before)
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists(), out)

    def test_an_odd_codex_rules_path_stops_before_anything_is_written(self):
        codex = self.home / ".codex"
        (codex / "rules/default.rules").mkdir(parents=True)
        (codex / "config.toml").write_text(PROFILE)
        before = self.rules.read_text()
        code, out = self.switch("apply")
        self.assertNotEqual(code, 0)
        self.assertIn("is not a file; nothing was written", out)
        self.assertEqual(self.rules.read_text(), before)
        self.assertEqual(self.snapshots(), [])
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists())

    def test_the_workspace_defaults_to_the_folder_this_checkout_is_in(self):
        code, out = self.switch("status", workspace=None)
        self.assertEqual(code, 0, out)
        self.assertNotIn("does not exist", out)
        self.assertNotIn("install_isolation.sh stopped", out)

    def test_a_refused_apply_saves_no_snapshot(self):
        (self.repo / "swe/README.md").write_text("changed after the commit\n")
        before = self.rules.read_text()
        code, out = self.switch("apply")
        self.assertEqual(code, 1, out)
        self.assertIn("%s/swe/README.md differs from HEAD" % self.repo, out)
        self.assertIn("nothing was written", out)
        self.assertEqual(self.snapshots(), [])
        self.assertEqual(self.rules.read_text(), before)
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists())
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertIn("would merge template changes into", out)

    def test_revert_refuses_a_manifest_that_names_another_file(self):
        self.assertEqual(self.switch("apply")[0], 0)
        keep = self.home / "notes.txt"
        keep.write_text("mine\n")
        manifest = self.snapshots()[0] / "manifest"
        manifest.write_text(manifest.read_text() + "absent\t%s\n" % keep)
        code, out = self.switch("revert")
        self.assertNotEqual(code, 0)
        self.assertIn("does not manage", out)
        self.assertTrue(keep.exists())
        self.assertTrue((self.etc / "claude-code/managed-settings.json").exists())

    def test_a_linked_hook_and_a_missing_board_are_left_alone(self):
        target = self.repo / "swe/.claude/scripts/old-pre-push"
        target.write_text("old hook\n")
        self.hook.unlink()
        self.hook.symlink_to(target)
        shutil.rmtree(self.context.parent)
        new_context = self.repo / "new-context.md"
        new_context.write_text("new context\n")
        code, out = self.switch("apply", "--context", str(new_context))
        self.assertNotEqual(code, 0)
        self.assertIn("no board", out)
        self.assertEqual(self.snapshots(), [])
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(target.read_text(), "old hook\n")

    def test_codex_gets_the_profile_and_the_same_rules_and_both_go_back(self):
        codex = self.home / ".codex"
        (codex / "attachments").mkdir(parents=True)
        (codex / "skills/openai-docs").mkdir(parents=True)
        (codex / "config.toml").write_text(PROFILE)
        agents = codex / "AGENTS.md"
        agents.write_text(self.rules.read_text())
        before = agents.read_text()
        code, out = self.switch("apply")
        self.assertEqual(code, 0, out)
        requirements = self.etc / "codex/requirements.toml"
        self.assertTrue(requirements.exists(), out)
        self.assertIn(FILLED, agents.read_text())
        self.assertIn("- A rule this checkout adds.\n", agents.read_text())
        self.assertNotEqual((codex / "config.toml").read_text(), PROFILE)
        installed_rules = codex / "rules/default.rules"
        self.assertEqual(installed_rules.read_bytes(), (self.repo / "swe/codex/default.rules").read_bytes())
        code, out = self.switch("revert")
        self.assertEqual(code, 0, out)
        self.assertFalse(installed_rules.exists(), out)
        self.assertFalse(requirements.exists(), out)
        self.assertEqual(agents.read_text(), before)
        self.assertEqual((codex / "config.toml").read_text(), PROFILE)

    def test_status_warns_when_codex_would_drop_instructions(self):
        codex = self.home / ".codex"
        codex.mkdir()
        (codex / "AGENTS.md").write_text("- a rule\n" * 4000)
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertIn("over its limit of 32768", out)
        (codex / "config.toml").write_text("project_doc_max_bytes = 65536\n")
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertNotIn("over its limit", out)

    def test_a_colliding_template_change_stops_before_anything_is_written(self):
        self.template.write_text(self.template.read_text().replace(PLACEHOLDER, "- A reworded rule.\n"))
        before = self.rules.read_text()
        code, out = self.switch("status")
        self.assertEqual(code, 0, out)
        self.assertIn("collision", out)
        self.assertNotIn("would merge template changes", out)
        self.assertEqual(self.switch("status", "--exit-code")[0], 2)
        code, out = self.switch("apply")
        self.assertNotEqual(code, 0)
        self.assertIn("collision", out)
        self.assertIn("nothing was written", out)
        self.assertEqual(self.rules.read_text(), before)
        self.assertEqual(self.snapshots(), [])
        self.assertFalse((self.etc / "claude-code/managed-settings.json").exists())

    def test_revert_needs_a_snapshot_and_bad_arguments_are_refused(self):
        code, out = self.switch("revert")
        self.assertNotEqual(code, 0)
        self.assertIn("nothing to revert", out)
        for args in ((), ("apply", "--context"), ("apply", "--context", "missing.md"), ("install",)):
            with self.subTest(args=args):
                code, _ = self.switch(*args)
                self.assertNotEqual(code, 0)
        self.assertEqual(self.snapshots(), [])


if __name__ == "__main__":
    unittest.main()
