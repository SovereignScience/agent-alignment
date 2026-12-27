# Review request

Fill this in when you hand a change to an independent reviewer, a person or
a fresh agent that has not seen your session. Give evidence, not your
verdict: a reviewer handed your conclusion tends to confirm it.

```
Review request (read-only)

Repo: <absolute path>
Range: <base>..<head> (branch <name>)
Goal: <what the change must do, or the path to its spec>
What changed and why: <two to four lines, by file or component>
Known risks and trade-offs: <what could break, downsides accepted>
Checks run (claims to verify):
- <command> -> <exit status, key output or log path>
Never ran: <tests, environments or live paths not exercised, and why>
Focus on: <the main workflow, invariants, what an attacker can reach>
Skip: style, naming, anything CI or lint enforces, <paths>
Limits: read-only. No edits, commits, pushes or host contact.

Report back:
- Findings graded P0 to P3 by harm and likelihood, as
  <kit>/swe/.claude/agents/code-reviewer.md defines them: file:line,
  what breaks, how it arises in normal use, the code or output that shows
  it, and how you confirmed it
- Parked, one line each, holding nothing: rare failures, as that file
  defines them
- Pre-existing, not from this change: listed separately
- What you checked and what you did not
- Verdict: any P0 or P1, yes or no, not a guarantee
```
