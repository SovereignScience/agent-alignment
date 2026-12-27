#!/usr/bin/env python3
"""Approve, evidence and close tasks from the terminal, as the owner.

    owner_review.py approve  --actor human:<name> AA-7 [AA-8 ...]
    owner_review.py evidence --actor human:<name> --note "<what ran and passed>" AA-7:AC-4 [...]
    owner_review.py close    --actor human:<name> AA-7 [AA-8 ...]
    owner_review.py summary  AA-7 [AA-8 ...]
    owner_review.py branches AA-7 [AA-8 ...]

Run it yourself; it writes to the board as a person. approve shows each
task's exact head commit and a one-line summary, names every other task
whose work its branch holds, asks y or n (d lists the commits and files
first) on every run, even where an approval is already recorded, and
records a yes as a review bound to those commits, in the form the review
section and merge_approved.py read; --record writes the IDs answered yes. An open review thread is shown first and can be
resolved there; a task with a thread left open is not approved. evidence
shows each named criterion's text, asks once, then records the note on each
that is not met for that text yet and whose task is in the pushed
integration branch. A criterion or task that changed while you were
answering is left as it is, for a fresh run. close marks done
every task the review section would let you mark done, and says why for the
rest; where a task's flag still asks you something it shows the flag and
closes the task only if you clear it there. summary says where each task stands, and branches prints each task's
linked branch. approve, evidence and close read every answer from the
terminal, not stdin; with no terminal they stop and write nothing. That
stops a piped answer, not a program that makes a terminal of its own.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import lattice_review as lr


class Board:
    def __init__(self, repo, board, main, lattice, actor=None):
        self.repo, self.board, self.main, self.lattice, self.actor = repo, board, main, lattice, actor

    def task(self, sid):
        task = lr.find_task(self.board, sid)
        if not task:
            sys.exit("owner_review: %s is not on the board at %s" % (sid, self.board))
        return task

    def find(self, sid):
        return lr.find_task(self.board, sid)

    def comments(self, sid):
        return lr.task_comments(self.lattice, self.board, sid)

    def write(self, *args):
        env = dict(os.environ, LATTICE_NO_UPDATE_CHECK="1", LATTICE_ROOT=str(self.board))
        done = subprocess.run([self.lattice, *args, "--actor", self.actor], cwd=self.board, env=env,
                              capture_output=True, text=True)
        if done.returncode:
            sys.exit("owner_review: lattice %s failed: %s" % (args[0], (done.stdout + done.stderr).strip()))


def first_line(text):
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), "")


def terminal():
    """The owner's answers, read from /dev/tty and not from stdin, so piped
    input cannot answer for the owner."""
    try:
        tty_in, tty_out = open("/dev/tty"), open("/dev/tty", "w")
    except OSError:
        sys.exit("owner_review: no terminal to answer on; nothing was written. Run it yourself at a terminal.")

    def ask(prompt):
        tty_out.write(prompt)
        tty_out.flush()
        answer = tty_in.readline()
        if not answer:
            raise EOFError
        return answer
    return ask


def approve(board, sids, ask, say=print):
    """Ask about each task in turn, every time: a recorded approval is shown,
    never taken as this run's answer. Returns the IDs answered yes."""
    approved, declined = [], []
    heads = {}
    pushed = "refs/remotes/origin/" + board.main
    base = pushed if lr.rev(board.repo, pushed) else board.main
    for sid in sids:
        waiting = lr.resolve_range(board.repo, board.task(sid), base)
        if waiting["mode"] == "branch":
            heads[sid] = waiting["head_sha"]

    def contains(outer, inner):
        return lr.git_result(board.repo, ("merge-base", "--is-ancestor", heads[inner], heads[outer])).returncode == 0

    for sid in sids:
        task = board.task(sid)
        rng = lr.resolve_range(board.repo, task, base)
        if rng["mode"] != "branch":
            say("%s: nothing to approve, its linked branch has no commits past %s" % (sid, base))
            continue
        recorded = lr.review_block(board.repo, task, base, board.comments(sid)) is None
        try:
            for thread in lr.review_threads(board.comments(sid)):
                if thread["state"] == "resolved":
                    continue
                last = thread["messages"][-1] if thread["messages"] else {}
                say("%s has an open thread (%s) on %s" % (sid, thread["state"], thread["anchor"]))
                say("    note: %s" % first_line("\n".join(l for l in thread["note"].splitlines() if not l.startswith("> "))))
                say("    last word, %s: %s" % (last.get("author") or "nobody", first_line(last.get("body"))))
                if ask("    Resolve this thread? [y/N] ").strip().lower() == "y":
                    board.write("react", sid, thread["root"]["id"], lr.RESOLVED)
            left = [t for t in lr.review_threads(board.comments(sid)) if t["state"] != "resolved"]
            if left:
                say("%s: not approved, %d thread(s) still open" % (sid, len(left)))
                continue
            stat = first_line(lr.run_git(board.repo, "diff", "--shortstat", rng["base_sha"], rng["head_sha"]))
            say("%s  %s  %s" % (sid, rng["head_sha"], task.get("title") or ""))
            say("    %d commit(s) past %s; %s" % (len(rng["commits"]), base, stat or "no file changed"))
            if recorded:
                review = lr.latest_review(board.comments(sid))
                say("    an approval is already recorded: by %s at %s; answer again for this run"
                    % (review.get("author"), review.get("created_at")))
            carried = lr.range_owners(board.repo, rng["base_sha"], rng["head_sha"])
            owners = {other for _, ids, _ in carried for other in ids}
            inner = sorted((owners | {other for other in sids if other in heads and other != sid and contains(sid, other)})
                           - {sid})
            if inner:
                say("    its branch also holds the work of %d other task(s): %s" % (len(inner), " ".join(inner)))
                say("    a yes here merges their commits too, so each of them must be approved as well")
                waiting = [other for other in inner if other in declined or not board.find(other)
                           or not {sha for sha, ids, _ in carried if other in ids}
                           <= lr.standing_approvals(board.repo, board.comments(other))]
                if waiting:
                    say("    not approved themselves: %s; this task is not merged until they are" % " ".join(waiting))
            answer = "d"
            while answer == "d":
                answer = ask("    Approve %s at %s? [y/N/d for the commits and files/q] " % (sid, rng["head_sha"][:12])).strip().lower()
                if answer == "d":
                    span = "%s..%s" % (rng["base_sha"], rng["head_sha"])
                    say(lr.run_git(board.repo, "log", "--oneline", "--no-merges", span).rstrip())
                    say(lr.run_git(board.repo, "diff", "--stat", rng["base_sha"], rng["head_sha"]).rstrip())
        except EOFError:
            say("no more answers; the remaining tasks were not asked about")
            break
        if answer == "q":
            break
        if answer != "y":
            say("%s: not approved" % sid)
            declined.append(sid)
            continue
        approved.append(sid)
        if recorded:
            say("%s: approved at %s (the recorded approval covers it)" % (sid, rng["head_sha"][:12]))
            continue
        body = "Owner approved (terminal, patch %s..%s), %s\n%s%s..%s\n\nApproved from the terminal.\n" % (
            rng["base_sha"][:12], rng["head_sha"][:12], time.strftime("%Y-%m-%d %H:%M:%S"),
            lr.REVIEWED, rng["base_sha"], rng["head_sha"])
        with tempfile.NamedTemporaryFile("w", suffix=".md") as note:
            note.write(body)
            note.flush()
            board.write("comment", sid, "--file", note.name, "--role", "review")
        say("%s: approved at %s" % (sid, rng["head_sha"][:12]))
    return approved


def evidence_due(board, sid, criterion):
    """(the criterion as the board holds it now, why it is not met or None,
    why its evidence cannot be recorded or None)."""
    task = board.task(sid)
    entry = next((c for c in task.get("acceptance_criteria", []) if c["id"] == criterion), None)
    if not entry:
        sys.exit("owner_review: %s has no criterion %s" % (sid, criterion))
    why = lr.unmet_criteria(task, board.comments(sid)).get(criterion)
    if not why:
        return entry, None, "already has evidence"
    if lr.resolve_range(board.repo, task, "refs/remotes/origin/" + board.main)["mode"] == "branch":
        return entry, why, "not recorded, the task is not in origin/%s yet" % board.main
    return entry, why, None


def evidence(board, pairs, note, ask, say=print):
    """Show why each criterion is not met, and its text, and ask once, naming the
    tasks, criteria and actor, before recording the note on each that still
    stands as it was shown."""
    todo, shown = [], []
    for pair in dict.fromkeys(pairs):
        sid, _, criterion = pair.partition(":")
        due = entry, why, refusal = evidence_due(board, sid, criterion)
        if refusal:
            say("%s %s: %s" % (sid, criterion, refusal))
            continue
        todo.append((sid, criterion, due))
        shown.append("    %s %s (%s): %s" % (sid, criterion, why, entry["outcome"]))
    if not todo:
        return
    say("evidence note: %s" % note)
    for line in shown:
        say(line)
    try:
        answer = ask("    Record it as %s on %s? [y/N] " % (board.actor, ", ".join("%s %s" % item[:2] for item in todo))).strip().lower()
    except EOFError:
        answer = ""
    if answer != "y":
        say("no evidence recorded")
        return
    for sid, criterion, due in todo:
        if evidence_due(board, sid, criterion) != due:
            say("%s %s: not recorded, it changed while you were answering; run evidence again" % (sid, criterion))
            continue
        board.write("comment", sid, note, "--role", "validation", "--criterion", criterion)
        say("%s %s: evidence recorded" % (sid, criterion))


def close(board, sids, ask, say=print):
    """Mark done what the review section would allow. A task whose flag still
    asks the owner something is closed only if the owner clears the flag
    here. Returns the IDs closed."""
    closed = []
    for sid in sids:
        task = board.task(sid)
        if task.get("status") == "done":
            continue
        if task.get("status") != "in_review":
            say("%s: left open: it is %s, and only a task in review can be marked done" % (sid, task.get("status")))
            continue
        block = lr.completion_block(board.repo, task, board.main, board.comments(sid))
        if block:
            say("%s: left open: %s" % (sid, block))
            continue
        flag = (task.get("needs_human") or {}).get("reason")
        if flag:
            say("%s is ready to close, and its flag still asks: %s" % (sid, flag))
            try:
                answer = ask("    Clear that flag and close %s? [y/N] " % sid).strip().lower()
            except EOFError:
                answer = ""
            if answer != "y":
                say("%s: left open: its flag is not cleared" % sid)
                continue
            now = board.task(sid)
            if (any(now.get(key) != task.get(key) for key in ("status", "needs_human", "acceptance_criteria"))
                    or lr.completion_block(board.repo, now, board.main, board.comments(sid))):
                say("%s: left open: it changed while you were answering; run close again" % sid)
                continue
            board.write("needs-human", sid, "--clear", "--note", "Cleared by the owner in the terminal when closing the task.")
        board.write("status", sid, "done", "--no-auto-review")
        say("%s: closed" % sid)
        closed.append(sid)
    return closed


def summary(board, sids, say=print):
    """Where each task stands. Returns the IDs that are not done."""
    groups = {"merged": [], "skipped": [], "closed": [], "still open": []}
    reasons = {}
    for sid in sids:
        task = board.task(sid)
        waiting = lr.resolve_range(board.repo, task, "refs/remotes/origin/" + board.main)["mode"] == "branch"
        groups["skipped" if waiting else "merged"].append(sid)
        if task.get("status") == "done":
            groups["closed"].append(sid)
        else:
            groups["still open"].append(sid)
            reasons[sid] = (("it is %s, and only a task in review can be marked done" % task.get("status")
                             if task.get("status") != "in_review" else None)
                            or lr.completion_block(board.repo, task, board.main, board.comments(sid))
                            or ("its flag is not cleared: %s" % task["needs_human"]["reason"] if task.get("needs_human") else "ready to close"))
    for name in ("merged", "skipped", "closed", "still open"):
        say("%-10s %2d  %s" % (name, len(groups[name]), " ".join(groups[name])))
    for sid in groups["still open"]:
        say("    %s: %s" % (sid, reasons[sid]))
    return groups["still open"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("approve", "evidence", "close", "summary", "branches"))
    parser.add_argument("--board", default=os.environ.get("LATTICE_ROOT", "."),
                        help="directory holding .lattice (default: LATTICE_ROOT, then cwd)")
    parser.add_argument("--repo", default=".", help="the main checkout (default: cwd)")
    parser.add_argument("--main", default="main", help="integration branch name")
    parser.add_argument("--actor", help="the person writing, human:<name>; needed by approve, evidence and close")
    parser.add_argument("--note", help="the evidence text, for evidence")
    parser.add_argument("--record", help="for approve: write the IDs answered yes to this file, one a line")
    parser.add_argument("items", nargs="+", help="task IDs, or <ID>:<criterion> pairs for evidence")
    args = parser.parse_args(argv)
    lattice = shutil.which("lattice")
    if not lattice:
        sys.exit("owner_review: lattice is not on PATH")
    writes = args.action in ("approve", "evidence", "close")
    if writes and not (args.actor or "").startswith("human:"):
        sys.exit("owner_review: --actor must be a person, human:<name>")
    if args.action == "evidence" and not args.note:
        sys.exit("owner_review: evidence needs --note")
    ask = terminal() if writes else None
    board = Board(Path(args.repo).resolve(), Path(args.board).resolve(), args.main, lattice, args.actor)
    if args.action == "approve":
        yes = approve(board, args.items, ask)
        if args.record:
            with open(args.record, "w") as out:
                out.writelines(sid + "\n" for sid in yes)
    elif args.action == "evidence":
        evidence(board, args.items, args.note, ask)
    elif args.action == "close":
        close(board, args.items, ask)
    elif args.action == "summary":
        summary(board, args.items)
    else:
        for sid in args.items:
            links = [link["branch"] for link in board.task(sid).get("branch_links", [])]
            if not links:
                sys.exit("owner_review: %s has no linked branch" % sid)
            print(sid, links[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
