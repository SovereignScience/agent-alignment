"""Command decisions under the managed invocation; no input command is executed.

Gcloud syntax: https://cloud.google.com/sdk/gcloud/reference
Project property read: https://cloud.google.com/sdk/gcloud/reference/config/get-value
GitHub API methods and fields: https://cli.github.com/manual/gh_api
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

GUARD = pathlib.Path(__file__).with_name("guard_outward.py")


def decision(guard, command):
    result = subprocess.run(["/usr/bin/python3", "-I", str(guard)], input=json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": command}}), text=True,
        capture_output=True, check=True, timeout=10)
    if not result.stdout.strip():
        return "allow"
    output = json.loads(result.stdout)["hookSpecificOutput"]
    value = output["permissionDecision"]
    if output["hookEventName"] != "PreToolUse" or value not in ("allow", "deny"):
        raise ValueError("invalid hook decision")
    return value


def check_case(guard, expected):
    actual = decision(guard, "git status")
    if actual != expected:
        raise AssertionError("expected %s, got %s" % (expected, actual))


class ShellCases(unittest.TestCase):
    def test_hidden_pushes_are_refused(self):
        commands = [
            'env -S "git push"', 'env --split-string="git push"',
            'env -iS "git push"', 'env -Sgit\\ push',
            'echo "$(git push)"', 'printf "%s" "$(git -C project push)"',
            'echo "$(printf "%s" "$(git push)")"',
            'echo "`git push`"', 'echo $(git push)',
            "sudo -u root git push", "bash -lc 'git push'",
            "find . -exec git push \\;",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_local_work_and_inert_literals_pass(self):
        commands = [
            'git add -u docs/a.md', 'git add --update -- docs/a.md',
            'git config --get core.hooksPath', 'git config --get user.name',
            "echo '$(git push)'", 'echo "\\$(git push)"',
            'echo "$(git status)"', 'echo "$(printf "%s" "$(git status)")"',
            "env -u EXAMPLE git status", 'git status # $(git push)',
            "git commit -m 'fix: parse empty headers'",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_unreadable_substitutions_are_refused(self):
        for command in ['echo "$(git push"', 'echo "$(git status"']:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")


class HookAndAliasCases(unittest.TestCase):
    def test_commits_that_skip_hooks_are_refused(self):
        commands = [
            "git commit -n -m 'fix: x'", "git commit -nm 'fix: x'",
            "git commit -anm 'fix: x'", "git -C project commit -n -m 'fix: x'",
            "git commit --amend -n", "git -c core.hooksPath=/dev/null commit -m 'fix: x'",
            "git -c core.hookspath= commit -m 'fix: x'",
            "git config core.hooksPath /tmp/none", "git config set core.hooksPath /tmp/none",
            "git config --global core.hooksPath /tmp/none",
            "git config unset core.hooksPath", "git config --unset core.hooksPath",
            "git commit --no-verif -m 'fix: x'", "git commit --no-veri -m 'fix: x'",
            "git --attr-source HEAD commit -n -m 'fix: x'",
            "git -c include.path=/tmp/other.cfg commit -m 'fix: x'",
            "git config include.path /tmp/other.cfg",
            "git -c includeIf.gitdir:/.path=/tmp/other.cfg commit -m 'fix: x'",
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null "
            "git commit -m 'fix: x'",
            "env GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\" git commit -m 'fix: x'",
            "export GIT_CONFIG_GLOBAL=/tmp/other.cfg; git commit -m 'fix: x'",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_aliases_cannot_hide_a_subcommand(self):
        commands = [
            "git -c alias.p=push p", "git -c alias.p='!git push' p origin",
            "git --config-env=alias.p=HIDDEN p", "git config alias.p push",
            "git config --add alias.p push", "git config set alias.p push",
            "git config --file .git/config alias.p push",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_ordinary_commits_and_config_reads_pass(self):
        commands = [
            "git commit -m 'fix: handle -n in the parser'", "git commit -m -n",
            "git commit -sm 'fix: x'", "git commit -F notes.txt",
            "git commit --author 'N <n@example.com>' -m 'fix: x'",
            "git commit --amend --no-edit", "git commit -v -m 'fix: x'",
            "git commit -m 'fix: x' -- -n", "git switch -c feature/x",
            "git -c core.quotepath=off status", "git config --get alias.p",
            "git config get alias.p", "git config core.hooksPath",
            "git config user.name", "git merge -n feature/x",
            "git merge --no-verify-signatures feature/x", "git commit -m 'fix: x' > commit.log",
            "env GIT_PAGER=cat git log -n 3",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class RootCases(unittest.TestCase):
    def test_a_session_never_runs_a_command_as_root(self):
        for command in ("sudo ls /etc/claude-code", "sudo -n true", "env X=1 sudo install -m 644 a /etc/a",
                        "doas rm /etc/claude-code/managed-settings.json", "su -c 'id'", "pkexec id",
                        "bash -c 'sudo id'", "true && sudo id"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
        for command in ("grep -n sudo swe/scripts/install_isolation.sh", "command -v sudo",
                        "echo 'the owner runs sudo'"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class WrappedCommandCases(unittest.TestCase):
    def test_a_push_or_root_command_behind_a_wrapper_is_still_refused(self):
        commands = [
            "bash -c -- 'git push origin main'", "cat <(git push origin main)",
            "echo 'git push origin main' | bash", "printf 'sudo id' | sh -s",
            "watch -n 1 git push origin main", "setsid git push origin main",
            "exec -a x git push origin main", "env --chdir /tmp git push origin main",
            "git send-pack origin main", "sudoedit /etc/hosts", "busybox su", "$'sudo' ls",
            "setsid sudo ls", "watch -n 1 sudo ls", "bash -c -- 'sudo ls'", "cat <(sudo ls)",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_the_app_command_given_to_the_local_browser_is_checked_too(self):
        for command in ("python3 scripts/local_browser.py --app 'git push origin main' http://127.0.0.1:1/",
                        "python3 scripts/local_browser.py --app='sudo ls' http://127.0.0.1:1/ shot:x",
                        "./scripts/local_browser.py --out x --app 'bash -c \"git push\"' http://localhost:1/"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
        for command in ("python3 scripts/local_browser.py --app 'python3 -m http.server 8123' http://127.0.0.1:8123/",
                        "python3 scripts/local_browser.py --app 'npm run dev' http://localhost:5173/ 'click:#push'"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_a_session_cannot_call_itself_a_cloud_session(self):
        for command in ("CLAUDE_CODE_REMOTE=true bash .claude/scripts/cloud_push.sh",
                        "export CLAUDE_CODE_REMOTE=true", "env CLAUDE_CODE_REMOTE=true bash x.sh"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_ordinary_uses_of_the_same_words_pass(self):
        for command in ("./su --help", "bin/su", "bash scripts/check_drift.sh", "bash -n scripts/x.sh",
                        "bash --version", "diff <(sort a.txt) <(sort b.txt)", "watch -n 1 date",
                        "busybox ls", "cat notes.txt | grep sudo", "echo \"$CLAUDE_CODE_REMOTE\""):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class ChangeFolderCases(unittest.TestCase):
    def test_a_command_that_changes_folder_is_refused(self):
        commands = [
            "cd swe", "cd swe && git status", "cd swe; git status", "(cd swe && git status)",
            'bash -c "cd swe && git status"', "pushd swe", "builtin cd swe",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_other_uses_of_cd_pass(self):
        commands = [
            "env -C swe git status", "git -C swe status", "make -C swe test",
            'grep -n "cd " notes.txt', "echo cd", "ls /tmp/cd/abcd",
            "cat > block.sh <<'EOF'\ncd ~/projects/x\ngit status\nEOF",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class LeadingAssignmentCases(unittest.TestCase):
    def test_a_command_after_a_leading_assignment_is_sent_back(self):
        commands = [
            "LATTICE_NO_UPDATE_CHECK=1 lattice show AA-1", "LC_ALL=C sort notes.txt",
            "GIT_DIR=.git git log", "A=1 B=2 make test", "git status && LC_ALL=C sort notes.txt",
            "(LC_ALL=C sort notes.txt)", 'bash -c "LC_ALL=C sort notes.txt"',
            'for f in a b; do LC_ALL=C sort "$f"; done',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_assignments_that_start_no_command_pass(self):
        commands = [
            "env LC_ALL=C sort notes.txt", "x=1", "x=$(git status)", "export LC_ALL=C",
            "grep NAME=value notes.txt", "echo a=b", "echo 'LC_ALL=C sort notes.txt'",
            "git -c core.quotepath=off status", "make VAR=x", "sort --key=2 notes.txt",
            'while IFS= read -r line; do echo "$line"; done < notes.txt', 'IFS=, read -r a b <<< "x,y"',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class RefusalWording(unittest.TestCase):
    def reason(self, command):
        result = subprocess.run(["/usr/bin/python3", "-I", str(GUARD)], input=json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": command}}), text=True,
            capture_output=True, check=True, timeout=10)
        return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"]

    def test_a_refusal_opens_with_its_own_reason_and_says_to_carry_on(self):
        for command, opening in (("git commit -n -m x", "Blocked: git commit -n, the short form of --no-verify."),
                                 ("git push origin main", "Blocked: git push.")):
            with self.subTest(command=command):
                reason = self.reason(command)
                self.assertTrue(reason.startswith(opening), reason)
                self.assertIn("Do not retry it another way.", reason)
                self.assertTrue(reason.endswith("Carry on with the work that does not need it."), reason)

    def test_a_cd_refusal_says_to_run_it_again_with_env_c(self):
        reason = self.reason("cd swe && git status")
        self.assertTrue(reason.startswith("cd in a command makes the owner approve it."), reason)
        self.assertIn("env -C <dir> <command>", reason)
        self.assertNotIn("remote writes", reason)

    def test_a_leading_assignment_is_sent_back_with_the_env_form(self):
        reason = self.reason("LC_ALL=C sort notes.txt")
        self.assertTrue(reason.startswith("A leading NAME=value makes the owner approve the command."), reason)
        self.assertIn("env NAME=value <command>", reason)
        self.assertNotIn("remote writes", reason)

    def test_an_in_place_edit_is_sent_back_to_the_edit_tool(self):
        commands = [
            "sed -i s/a/b/ notes.txt", "sed -i.bak 's/a/b/' notes.txt", "sed --in-place s/a/b/ notes.txt",
            "sed -Ei 's/a+/b/' notes.txt", "sed 's/a/b/' -i notes.txt", "/usr/bin/sed -i s/a/b/ notes.txt",
            "perl -pi -e 's/a/b/' notes.txt", "perl -i -pe 's/a/b/' notes.txt", "perl -i.bak -pe 's/a/b/' notes.txt",
            "git status && sed -i s/a/b/ notes.txt", "env LC_ALL=C sed -i s/a/b/ notes.txt",
            "echo $(sed -i s/a/b/ notes.txt)", "find . -name '*.txt' -exec sed -i s/a/b/ {} +",
            "printf notes.txt | xargs sed -i s/a/b/",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
                reason = self.reason(command)
                self.assertTrue(reason.startswith("sed -i and perl -i edit a file from the shell"), reason)
                self.assertIn("Change the file with the Edit tool", reason)
                self.assertNotIn("remote writes", reason)
        reason = self.reason("sed -i s/a/b/ .claude/settings.json")
        self.assertTrue(reason.startswith("Blocked: changing an agent guardrail from the shell."), reason)

    def test_sed_and_perl_that_only_read_pass(self):
        for command in ("sed -n 1,20p notes.txt", "sed 's/a/b/' notes.txt", "sed 's/a/b/' notes.txt > out.log",
                        "sed -e 's/i/I/' notes.txt", "perl -ne 'print if /a/' notes.txt",
                        "perl -Mstrict -e 'print 1'", "perl -le 'print 1'"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_a_standalone_assignment_before_a_command_is_sent_back(self):
        for command in ("DIR=/tmp/x; ls $DIR", "DIR=/tmp/x && ls $DIR"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
                self.assertTrue(self.reason(command).startswith(
                    "A leading NAME=value makes the owner approve the command."))
        self.assertEqual(decision(GUARD, "IFS= read -r line"), "allow")
        self.assertTrue(self.reason("DIR=x; git push origin main").startswith("Blocked: git push."))


class SplitCommandCases(unittest.TestCase):
    def test_a_continued_line_is_read_as_one_command(self):
        commands = [
            "git commit -m 'fix: x' \\\n  --no-verify", "git commit \\\n -n -m 'fix: x'",
            "git \\\n push origin main", "git worktree \\\n prune",
            "lattice status AA-1 \\\n done --actor agent:claude",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_a_redirect_does_not_end_the_command(self):
        commands = [
            "git commit -m 'fix: x' 2>&1 --no-verify", "git commit -m 'fix: x' > log.txt -n",
            "lattice 2>&1 next", "lattice complete 2>/dev/null AA-1",
            "git worktree 2>/dev/null prune",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")


class WorktreeCases(unittest.TestCase):
    def test_prune_is_refused_and_named_worktrees_pass(self):
        for command in ("git worktree prune", "git -c gc.worktreePruneExpire=now gc",
            "git config gc.worktreePruneExpire now", "git -C project worktree prune --expire now",
                        "bash -c 'git worktree prune'"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
        for command in ("git worktree list", "git worktree add .worktrees/AA-1 -b feature/AA-1-x main",
                        "git worktree remove .worktrees/AA-1"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class LatticeCases(unittest.TestCase):
    def test_owner_actions_are_refused(self):
        commands = [
            "lattice next", "lattice next --claim --actor agent:claude",
            "lattice complete AA-1 --actor agent:claude",
            "lattice status AA-1 done --actor agent:claude",
            "lattice status AA-1 done --no-auto-review --actor agent:codex",
            "env LATTICE_NO_UPDATE_CHECK=1 lattice status AA-1 done --actor agent:claude",
            "lattice comment AA-1 approved --actor human:owner",
            "lattice comment AA-1 approved --actor=human:owner",
            "lattice comment AA-1 approved --actor agent:claude --on-behalf-of human:owner",
            "lattice needs-human AA-1 --clear --note ok --actor Human:owner",
            "lattice comment AA-1 'Reviewed: abc' --role review --actor agent:claude",
            "lattice comment AA-1 ok --role=plan-review --actor agent:claude",
            "python3 swe/tools/lattice-review/owner_review.py approve --actor human:owner AA-1",
            "env LATTICE_ROOT=. python3 swe/tools/lattice-review/owner_review.py close --actor human:x AA-1",
            "python3 -I tools/lattice-review/merge_approved.py --check true AA-1",
            "bash swe/scripts/finish_batch.sh --actor human:owner AA-1",
            "env -C swe ./scripts/finish_batch.sh --actor human:owner AA-1",
            "python3 -I -m owner_review approve --actor human:x AA-1",
            "python3 -c 'import owner_review; owner_review.main([])'",
            "python3 swe/tools/lattice-review/owner_review.p? approve --actor human:x AA-1",
            "env LATTICE_ROOT=. python3 merge_approved.py --check true AA-1",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")

    def test_reading_testing_and_staging_the_owner_scripts_pass(self):
        for command in ("cat swe/tools/lattice-review/owner_review.py",
                        "grep -n merge swe/tools/lattice-review/merge_approved.py",
                        "git diff -- swe/scripts/finish_batch.sh",
                        "git add swe/tools/lattice-review/owner_review.py swe/scripts/finish_batch.sh",
                        "python3 -m py_compile swe/tools/lattice-review/owner_review.py",
                        "bash -n swe/scripts/finish_batch.sh",
                        "python3 -m unittest test_owner_review test_merge_approved",
                        "lattice comment AA-1 'Changed merge_approved.py' --actor agent:claude"):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_agent_board_work_passes(self):
        commands = [
            "lattice show AA-1", "lattice comments AA-1 --json", "lattice plan AA-1",
            "lattice status AA-1 in_review --no-auto-review --actor agent:claude",
            "lattice status AA-1 in_progress --actor agent:codex",
            "lattice comment AA-1 'the checks are done' --role validation --actor agent:claude",
            "lattice comment AA-1 done --actor agent:claude",
            "lattice needs-human AA-1 'Need: approve plan' --actor agent:claude",
            "lattice attach AA-1 out.txt --title 'review notes' --actor agent:claude",
            "lattice branch-link AA-1 feature/AA-1-x --actor agent:claude",
            "lattice criterion add AA-1 'The owner sees the done state' --actor agent:claude",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_the_refusal_says_what_to_do_instead(self):
        result = subprocess.run(["/usr/bin/python3", "-I", str(GUARD)], input=json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": "lattice complete AA-1"}}),
            text=True, capture_output=True, check=True, timeout=10)
        reason = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("in_review", reason)
        self.assertNotIn("remote writes", reason)


class GcloudCases(unittest.TestCase):
    def test_only_the_approved_reads_pass(self):
        commands = [
            'gcloud version', 'gcloud --version', 'gcloud -v',
            'gcloud help', 'gcloud --help', 'gcloud -h',
            'gcloud config get-value project',
            'gcloud --configuration list config get-value project',
            'gcloud config --configuration=describe get-value project',
            'gcloud --project=list config get-value project --account describe',
            'gcloud --quiet config get-value project --format=value',
            'gcloud --verbosity info version',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")

    def test_other_operations_and_unsupported_options_are_refused(self):
        commands = [
            'gcloud projects delete list',
            'gcloud auth print-access-token --account list',
            'gcloud --configuration list projects delete describe',
            'gcloud projects delete describe --project=list --account info',
            'gcloud secrets versions access list --secret describe',
            'gcloud config set project list',
            'gcloud config get-value auth/access_token',
            'gcloud projects list', 'gcloud projects describe list',
            'gcloud version --flags-file fake.yaml',
            'gcloud --flags-file=fake.yaml config get-value project',
            'gcloud --credential-file-override=fake.json version',
            'gcloud --account', 'gcloud --project= version',
            'gcloud --unknown list version', 'gcloud --configuration --version',
            'gcloud version projects delete list',
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")


class GithubCases(unittest.TestCase):
    def test_rest_api_data_flags_do_not_hide_posts(self):
        for command in ('gh api repos/example/issues -ftitle=example',
                        'gh api repos/example/issues -Ftitle=example',
                        'gh api repos/example/issues --method=POST',
                        'gh api repos/example/issues -XPOST',
                        'gh api repos/example/issues --raw-field=title=example'):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "deny")
        for command in ('gh api repos/example/issues',
                        'gh api repos/example/issues -XGET -fq=example'):
            with self.subTest(command=command):
                self.assertEqual(decision(GUARD, command), "allow")


class HarnessTests(unittest.TestCase):
    def test_bad_decisions_crashes_and_invalid_output_fail_the_process(self):
        fixtures = ["", "raise SystemExit(7)\n", "print('invalid output')\n"]
        with tempfile.TemporaryDirectory() as folder:
            guard = pathlib.Path(folder, "fixture.py")
            for source in fixtures:
                with self.subTest(source=source):
                    guard.write_text(source)
                    result = subprocess.run([sys.executable, __file__, "--case", str(guard), "deny"],
                                            text=True, capture_output=True, timeout=10)
                    self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--case"]:
        check_case(pathlib.Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
