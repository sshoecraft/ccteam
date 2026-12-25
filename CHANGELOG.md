# Changelog

## 0.11.5 — Messages between sessions

Continues after 0.11.4 was installed. Sessions already open need
`/reload-plugins`, because the hooks changed.

- A session busy with a long turn hears every message as it comes. It heard
  the first, and the rest only when the turn ended or it edited a file.
- A session that has just reconnected is no longer reported as both reached
  and not reached.

## 0.11.4 — Messages between sessions

Continues after 0.11.3 was installed.

- What is sent to a session that is gone reaches the one now open in the same
  project on the same machine, which is told who it was meant for. Starting a
  new conversation instead of continuing the old one lost the replies to
  earlier questions. With several sessions open there, the sender chooses.

## 0.11.3 — Messages between sessions

Continues after 0.11.2 was installed.

- A message or reply reaches a session that has reconnected or was closed and
  continued since. Its ID changed each time, and what was sent to the old one
  failed. IDs now carry the part of Claude Code's session ID that stays.
- Works together with 0.11.2; the improvement is on the sending side.

## 0.11.2 — Messages between sessions

Continues after 0.11.1 was installed.

- `install.sh` puts ccteam's own section in `~/.claude/CLAUDE.md`: reply to a
  ccteam message only when it asks for one. A general rule that every message
  gets a reply would have each session answer every broadcast, and then each
  answer. Only the text between ccteam's markers is ever changed.
- The installed plugin takes its version from `VERSION`.
- Publishing reports under `not_listening` the sessions that have a message
  but will not see it unless they look. Such a session was opened before the
  plugin had its message hook, and was reported as delivered to.
- A session that cannot be woken says so to its user, with the remedy
  (`/reload-plugins`), and gets its messages when it edits a file.
- A message is presented as a colleague's request. Told only that it did not
  come from the user, sessions refused harmless requests.

## 0.11.1 — Messages between sessions

Continues after 0.11.0 was installed.

- `install.sh` installs the plugin from a copy in `~/.local/share/ccteam`, and
  checks that Claude Code uses it. Since 0.8.0 it registered the source
  directory, which Claude Code reads live: edits to the hooks ran at once in
  every session on every machine sharing the directory. A new hook met an
  installed command that did not know it, whose usage error exits with 2, the
  code that wakes a session, and so sessions were woken in a loop.
- A command line `ccteam` does not understand exits with 64, never 2.

## 0.11.0 — Messages between sessions

- Sessions can send each other messages, on one machine or several: to a
  topic, to one session, or to another open project. Tools `publish`,
  `subscribe`, `unsubscribe` and `inbox`, and commands `ccteam publish` and
  `ccteam inbox`. A message wakes an idle session.
- Each machine has its own key. Announces are signed and everything between
  sessions is encrypted, locks included. Anyone on the network could take or
  force a lock before. Public keys go in the project's `.ccteam/nodes/`, which
  is kept out of git. Needs the `cryptography` package.
- A session that takes over the port of one that just ended is no longer cut
  off until the old one times out.
- Sessions must all run 0.11.0 to see each other.

## 0.10.0 — Locks across projects

- A session that edits a file in another session's project locks it with the
  sessions there. Each project only locked among its own sessions, so such an
  edit excluded nobody. Nested projects are covered the same way.
- The message for a refused edit names the ccteam tools without a prefix; the
  one it gave does not exist when ccteam is installed as a plugin.
- The `claim`, `release` and `force_claim` tools accept absolute paths. One
  used to take a lock no edit would ever check.

## 0.9.1 — No configuration

Continues after 0.9.0 was installed.

- Two machines join when either one hears the other. Between a Linux host and
  a Mac on one switch, multicast arrived in one direction only: the Mac held
  the lock table and never answered the Linux sessions, which it had not
  heard of, so their edits went ahead without locks.

## 0.9.0 — No configuration

- Sessions find each other and lock with no configuration and no server. NATS
  is used only when a NATS URL is set. It was the default, so sessions sharing
  files over NFS ran with no locking and a message about a missing server.
- Whether sessions share files is detected, from the inode number a network
  filesystem gives every client. The `shared_filesystem` setting,
  `CCTEAM_SHARED` and `install.sh --shared` are gone.
- A `peers` list in the configuration names hosts on other networks, which
  automatic discovery does not reach. One side naming the other is enough.
- `~/.ccteam`, where ccteam keeps its own files, no longer makes the home
  directory the project of everything below it that has no other marker.
- The `peers` tool also lists sessions in a separate copy of the project.
- When the session holding the lock table cannot be reached, edits go ahead
  with a warning. They were refused.
- Sessions must all run 0.9.0 to see each other.

## 0.8.0 — The installer

- `install.sh` installs ccteam and its Claude Code plugin, and is safe to
  re-run to upgrade. `--shared DIR` also sets a project up for a shared
  filesystem. It requires ccenv, which provides `ccenvmcp`, and stops before
  changing anything when that is missing.
- It builds from a clean copy of the source. The leftover `build/` directory
  could otherwise be packaged in place of newer source.
- `.claude-plugin/marketplace.json` lets `claude plugin install` install the
  plugin from this repository; the documented `claude plugin install ./plugin`
  is not something the current Claude Code accepts.
- The plugin's version now follows ccteam's.

## 0.7.0 — Several sessions in one project on one machine

- Each session has its own hook socket, named for its Claude Code process
  instead of for the project. A second session in a project used to delete
  the first one's socket and take its place, so both sessions' edits were
  locked in the second one's name and never excluded each other.
- A hook finds its server through its own process ancestry and the server
  works out the project-relative path, so locking no longer stops when a
  session changes into a subdirectory with its own project marker.
- `ccteam` commands run outside a session use the project's only session, or
  ask for `--session PID` when there are several.
- `dlm_port` is the first of 64 ports to try; a fixed port kept every session
  after the first on a machine from starting.
- A refused edit names the machine and process holding the file; it said
  "pid 0" when the holder was not the lock master.
- Notebook edits are locked. The hook looked for the path under the wrong
  name and let every one through.
- Sockets left by killed sessions are removed when a server starts.

## 0.6.0 — ccdirector moved to ccenv

- ccdirector (`ccteam/director/`, the `ccdirector` command, its prompts,
  tests, fixtures and `docs/director.md`) moved to ccenv as its own package,
  `ccenv/ccdirector/`, installed by ccenv's `install.sh`. It had come to use
  nothing of ccteam: every session it starts is a ccloop run, it reads the
  project's board through ccenv's ccproject tools, and it serialises its
  workers' writes with its own lease file rather than ccteam's lock layer.
  Kept here, a ccenv install would also have removed it, because ccenv
  removes ccteam as a retired component.
- `docs/architecture.md` describes ccteam alone again, and says why the two
  must not run in the same sessions.
- The 0.4.0–0.5.1 entries below record ccdirector's history while it lived
  here.

## 0.5.1 — Director: workers

Continues the worker work after 0.5.0 was installed.

- `ccdirector plan show` crashed (`KeyError: 'check'`) on a plan accepted
  before items had checks, which is the first command the director runs in a
  project with such a plan (warrior, mxfs). It now renders the plan and marks
  each item's missing check, so the director can resubmit it.

## 0.5.0 — Director: workers

`ccdirector start` now carries the plan out instead of stopping at it: worker
sessions take the plan's items one at a time in one shared tree while the
director steers, until the project's gate passes or the director records why
nothing can progress. (0.4.4 was installed mid-way through this work to run
the end-to-end test; this entry covers all of it.)

- Two director runs: PLANNING (ends on an accepted plan, as before) and
  STEERING (`ccdirector wait` for events; `plan submit` to revise the work;
  ends only through `goal-done`, which runs the gate, or `goal-stuck REASON`,
  refused while work can still progress). `--plan-only` keeps the old stop.
- Workers: headless ccloop runs launched and restarted by a supervisor in
  `ccdirector start`, up to `--workers`, as many as there is work for. A
  worker loops on `ccdirector item next --wait` / `item done ID` / `item park
  ID --reason`; `NONE` ends its run. Logs in `.ccteam/director/workers/`.
  Items a dead worker held go back to pending.
- The plan: items are no longer allocated to workers and paths are no longer
  owned (in mxfs nearly every item touches the same sources, which ownership
  serialised onto one worker). Items gain `check` (the command that decides
  the item is done, run by ccdirector, at most 540 s), `section`, `interface`
  (runs alone) and `resources` (exclusive between items). `allocation` and
  `shared` are gone.
- One write to a file at a time: each worker's PreToolUse hook takes the
  file's lease (an O_EXCL file under `.ccteam/director/locks/`) and
  PostToolUse releases it; abandoned leases expire after 20 s; the hook
  refuses the edit on any error. Logged to `locks.log`.
- Work state in `.ccteam/director/state.json` and `events.jsonl` under one
  POSIX lock; `ccdirector status` shows it.
- Options: `--effort`, `--worker-cutoff`, `--worker-effort`,
  `--worker-model`, separate from the director's `--cutoff` and `--model`.
- Board and queue detection asks the ccproject tools instead of testing for
  `.ccproject/criteria.json`, so projects whose `config.json` keeps the files
  elsewhere (mxfs: `data/`) are seen; the done-check had reported mxfs as
  having nothing that defines done.
- Tests: work state and the ready rule, the edit lock (including four real
  processes racing on one file), worker launch settings and the worker and
  director commands; `tests/e2e_director.py` runs the whole thing with real
  Claude sessions on a throwaway project.
- `docs/director.md` and `docs/architecture.md` describe the design as built.

## 0.4.4 — Director

Continues the director work after 0.4.3 was installed: groundwork for workers
sharing one tree.

- `tests/probe_stale_edit.py`: runs real `claude -p` sessions to record what
  Claude Code does when a file a session has read is changed by another
  session or process before the session writes it. Run by hand; not collected
  by pytest. On Claude Code 2.1.319: Edit applies on top of the other change
  and notes that the file holds changes not in the session's context; Write
  is refused with "File has been modified since read". Neither loses the
  other session's change.

## 0.4.3 — Director

Continues the director work after 0.4.2 was installed.

- `ccdirector plan done`: writes the director's ccloop `criteria-met` marker.
  The director could never finish its run: the marker is under the project
  root, and its deny rule blocked both the Write tool and the `echo YES`
  ccloop tells it to run, so the Stop hook re-fed it indefinitely. Refused
  outside a ccloop run, with no accepted plan, with a stored plan that no
  longer validates, or with a plan older than the current goal.
- The director's exit criteria and prompt now say the run ends with a plan
  and changes nothing on the board, and the prompt has it report "plan
  accepted" with the board's real standing instead of "the criteria are met",
  which read as the release criteria being met.

## 0.4.2 — Director

Continues the director work after 0.4.1 was installed.

- `ccdirector --cutoff N`, accepted before or after `start`: the director's
  ccloop relay cutoff in thousands of tokens (0 = relay only when the context
  window fills), passed to ccloop on the start and on every resume. Without it
  ccloop's default applies, as before.

## 0.4.1 — Director

Continues the director work after 0.4.0 was installed.

- The director session's edit ban is now the single deny rule
  `Edit(//<root>/**)`. Claude Code checks Edit, Write and NotebookEdit against
  `Edit` rules, so the `Write(...)` and `NotebookEdit(...)` rules 0.4.0 also
  emitted were never consulted and drew "Deny rule ... never matches"
  warnings at every director start. The ban itself is unchanged.

## 0.4.0 — Director

Adds a director: a supervisor that splits one project among several Claude
Code worker sessions on one machine, in one working tree, each relayed to a
fresh session by ccloop when its context fills, each optionally on its own
Claude account. ccteam's lock layer becomes the enforcement point for the
director's section ownership.

- `ccdirector` command (`ccteam/director/`):
  - `ccdirector goal`: the goal-finder. One read-only `claude -p`
    (`--tools Read,Grep,Glob`, `--json-schema`) that finds the goal from the
    project's criteria board, then its defect queue, then its contents, or
    reports that there is none. Its answer is re-checked field by field and
    against the board; a usage limit, error, timeout or bad answer is a
    nonzero exit, never a goal.
  - `ccdirector start`: resolves the goal (`--goal` or the goal-finder;
    stops when none is found), then runs the director — a project-manager
    session under ccloop, unmodified, with its own system prompt and deny
    rules on every edit under the project root — until it submits an
    accepted work plan. Reopens the run with the problems when it ends
    without one.
  - `ccdirector plan submit|show|schema`: the director's only way to write
    its plan. Refuses overlapping path ownership, dependency cycles, double
    allocation and more workers than available; writes `plan.json` and
    `plan.md` atomically.
  - `ccdirector check`: the done-check, run through the project's own
    `ccproject_criteria.py --gate` (or the defects gate when a project keeps
    only a queue).
- Tests for all of the above; the adapter tests run against outputs recorded
  from real `claude -p` runs, and the done-check tests against the real
  ccproject tools.
- `docs/director.md`: design of the director, goal resolution, the plan, the
  done-check, workers, and the alternatives evaluated (Claude Code agent
  teams, awslabs/cli-agent-orchestrator, claude-coordinator, git worktrees,
  compaction).
- `docs/architecture.md`: the two operating modes (multi-developer
  replication, single-host director) and the director's modules.
