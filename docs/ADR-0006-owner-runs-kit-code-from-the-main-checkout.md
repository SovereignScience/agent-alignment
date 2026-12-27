---
status: proposed
date: 2026-11-28
applies-to:
  - swe/scripts/install_isolation.sh
  - swe/scripts/switch_rules.sh
  - swe/scripts/kit_files.sh
  - swe/scripts/task_worktree.sh
  - swe/scripts/git_elsewhere.sh
  - swe/tools/lattice-review/merge_approved.py
---

# ADR-0006: The owner runs kit code only from the main checkout, which sessions cannot write, and only the pushed main installs

## Context

The owner runs this kit's code outside the sandbox. Claude Code runs the
status line script from the session's project folder. `board` runs the
main checkout's review tool for every project's board.
`install_isolation.sh` installs the managed layer with sudo, and
`finish_batch.sh` runs the kit's test suites before a merge. A session
opened at the main checkout could write all of that, and `.git` too, so
its change ran with the owner's rights at the next status refresh,
`board` or install. The installer checked only that HEAD contained main,
then read its inputs from the working folder.

## Decision

- The installer adds write denials, for Claude Code and Codex, on each
  tracked top-level entry of the main checkout, on its `.git`, and on
  the board's `.lattice/.git`, whose settings and hooks the owner's Git
  runs when it syncs the board. Codex cannot read `.lattice/.git`
  either: its rules apply in every project, and the board's Git is the
  owner's to run. `.lattice` and `.worktrees` are never
  tracked, so sessions still write the board and task worktrees.
- A session can still move `.lattice`, Git folder and all, and put
  another Git folder in its place. The owner's scripts run Git in
  `.lattice` only while `.lattice/.git` has the inode and birth time
  pinned as `lattice-board.gitdir` in the project's Git config.
  `board_setup.sh` pins the folder it makes; an older board is pinned
  once after a yes at the terminal.
- `install_isolation.sh --apply` and `switch_rules.sh apply` run only
  from the main checkout, on main, with no tracked file changed and
  nothing staged, at main's fetched upstream where it has one. Anything
  else is refused before anything is written. They install only files in
  HEAD. Each tracked file is compared with HEAD by content, since an
  index flag can keep a change out of `git status`.
- The owner runs Git in a task worktree with `task_worktree.sh git
  <ID>`, which uses the Git folder the main checkout keeps for that
  worktree. A session can rewrite the worktree's `.git` file to name a
  Git folder whose settings or hooks run a program; that file is never
  read.
- `merge_approved.py` runs the pre-merge checks in a new folder under
  `~/.config/agent-alignment`, which both clients' managed rules keep
  sessions out of, and removes it afterwards. The installers and
  `finish_batch.sh` keep what they stage and the approvals they pass on
  in such a folder too.
- Python that the owner's scripts and the hooks run inline is
  `/usr/bin/python3 -I`, so a module in the current folder is not loaded.

## Rejected options

- Staging the installer's inputs from the commit with `git show` or
  `git archive`. The installer and the scripts it sources run from the
  working folder themselves, so whoever can change the inputs can change
  the script that would export them. Once sessions cannot write the
  checkout and the tracked files must equal HEAD, the tracked files in
  the working folder are the commit, and the scripts read only tracked
  files from it.
- Checks inside the scripts without the write denial: a session that
  edits a script removes its check with it.
- Denying the whole checkout and reopening `.lattice` and `.worktrees`:
  Claude Code cannot reopen a write inside a denied folder.
- A fixed list of paths in the managed example: a machine path in a
  public file, and it drifts as top-level entries change.
- A separate copy of the kit outside every session's reach, refreshed
  from the pushed commit, for every owner-run command: the strongest
  split, but the board function, hooks, notes and `finish_batch.sh` all
  change, and the owner keeps two checkouts. It is the next step if a
  client cannot enforce the denial.
- Running the pre-merge checks under `/tmp`: Codex's workspace profile
  may write there.
- Installing from any HEAD that contains main: an unpushed commit could
  then install.

## Consequences

- Sessions at the main checkout write only `.lattice` outside its
  `.git`, `.worktrees` and untracked top-level entries: no fetch, commit
  or ref change there or on the board.
- A tracked top-level entry added later is denied at the next install.
  An untracked one stays writable, an `AGENTS.override.md` or
  `CLAUDE.local.md` included; `git status` shows it.
- A tracked link is protected only through its target: a session can
  replace the link itself. So the top-level `AGENTS.md` is a file and
  `CLAUDE.md` a file that imports it. The tracks' links lie inside
  denied folders. A Claude Code window opened in a track folder treats
  that import as external and loads it only once it is approved in a
  terminal session; the main checkout is the folder to open.
- Codex sessions in every project can read everything under the main
  checkout's tracked top-level entries and its `.git`, untracked and
  ignored files under them and unpushed task branches included. They
  cannot read the board's history; the rest of `.lattice` is never named.
  The denial names one path, so it does not cover a board that a session
  at the main checkout has moved.
- In a Codex session at the main checkout, `git -C .lattice` finds no
  board repository and answers for the source repository, whose `.git`
  is read-only there. Sessions use the `lattice` command instead.
- The pin is checked before each Git command on the board, not held
  during it. A session that swaps `.lattice` between the two is not
  caught, and the first pin trusts the folder it finds. The owner ends
  every session in a project before pinning or syncing its board.
- An install needs the pushed and fetched main. To try a branch's rules,
  land it, then install from main, with `switch_rules.sh revert` as the
  undo.

## Confirmation

In `swe/scripts/test_install_isolation.py`,
`test_the_main_checkout_is_named_read_only_for_both_clients` and the
`test_apply_refuses_*` tests pass; so do
`test_a_refused_apply_saves_no_snapshot`,
`test_an_untracked_agent_or_command_file_is_not_installed` and
`test_a_linked_board_or_context_is_refused_and_its_target_left_alone` in
`swe/scripts/test_switch_rules.py`,
`test_owner_git_never_follows_the_worktree_s_git_file` in
`swe/scripts/test_task_worktree.py`,
`test_a_git_folder_put_in_place_of_the_pinned_one_is_refused_before_git_runs_there`
in `swe/scripts/test_board_update.py`,
`test_a_git_folder_put_in_place_of_the_pinned_one_stops_the_board_sync_before_git_runs_there`
in `swe/scripts/test_finish_batch.py`, and
`test_checks_run_where_sessions_cannot_write` in
`swe/tools/lattice-review/test_merge_approved.py`. After an install, a
fresh session of each client at the main checkout cannot write, rename
or delete `swe` or anything in `.git` or `.lattice/.git`, and can write
the rest of `.lattice`. Codex cannot read `.lattice/.git`.
