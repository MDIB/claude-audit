# claude-audit

Visibility and control over what Claude Code does on your machine: a real-time
**audit TUI** for every command it runs, and a **credential clearance guard**
that stops it from using any credential without your explicit, recorded
permission.

```
┌─────────────┐  PreToolUse   ┌──────────────────────┐        ┌─────────────────┐
│ Claude Code │──────────────▶│ credential-guard.sh  │───────▶│ encrypted,      │
│  (+ agents) │               │  detect → check      │  read  │ HMAC-signed     │
│             │               │  → allow / deny      │        │ registry + log  │
│             │  PreToolUse   ├──────────────────────┤        ├─────────────────┤
│             │──────────────▶│ audit-bash.sh        │───────▶│ ~/.claude/audit/│
└─────────────┘               │  log every command   │ append │ <project>.log   │
                              └──────────────────────┘        └────────┬────────┘
      you ◀── four-way clearance conversation ◀── guard        ┌───────▼───────┐
      you ◀── guard-ctl.sh list / decisions.log                │ claude-audit  │
                                                               │ TUI (live)    │
                                                               └───────────────┘
```

**Contents**
[Why this exists](#why-this-exists) ·
[Quick start](#quick-start) ·
[The audit hook](#the-audit-hook) ·
[The credential clearance guard](#the-credential-clearance-guard) ·
[The TUI monitor](#the-tui-monitor) ·
[The session audit pane](#the-session-audit-pane) ·
[Installation](#installation) ·
[Configuration](#configuration) ·
[CLI reference](#guard-ctl-cli-reference) ·
[Cryptographic design](#cryptographic-design) ·
[Recipes](#recipes) ·
[Troubleshooting](#troubleshooting) ·
[Testing](#testing) ·
[Project structure](#project-structure)

---

## Why this exists

Claude Code is powerful — it runs bash commands, edits files, and spawns
sub-agents autonomously. That's great for productivity, but it creates two
blind spots:

1. **What exactly is Claude doing right now, across all your open projects?**
2. **Whose identity is it acting under?** An agent that can read
   `~/.config/<service>/credentials.json` can silently impersonate *you* —
   open PRs as you, push as you, call APIs as you.

Both blind spots are real, not hypothetical. This project's guard exists
because an agent opened a PR under its owner's admin identity: a skill file
pointed at the owner's credentials file and nothing was in place to say no.
The guard's *skill-supplied credential gate* (detection branches 4–6) exists
because of the sequel: even after the guard was installed, an agent re-used a
credential path remembered from earlier in its own conversation and talked
the owner into clearing it under a wrong description. Lesson: **the guard
asks about credential *identities*, and detection must catch every road a
credential can travel** — files, remotes, secret stores, inline URLs, literal
headers — no matter whether the instruction came from a skill, a memory, or
the agent's own history.

`claude-audit` is four pieces:

| Piece | What it is | Where it lives after install |
|---|---|---|
| **Audit hook** | `PreToolUse` hook logging every bash command (incl. sub-agents), race-safe via `flock` | `~/.claude/hooks/audit-bash.sh` → logs in `~/.claude/audit/` |
| **Credential clearance guard** | `PreToolUse` hook on `Bash\|Read\|Grep\|Glob` blocking un-cleared credential use | `~/.claude/hooks/credential-guard.sh` + `~/.claude/guard/` |
| **TUI monitor** | `textual` terminal UI tailing the audit logs live | `claude-audit` command |
| **Session audit pane** | Claude Code mod: `/audit` opens this session's commands, pretty-printed, with a "why did you run this?" thread on each | `session-audit/` (install from this repo's marketplace) |

---

## Quick start

```bash
git clone https://github.com/MDIB/claude-audit.git && cd claude-audit
cp config.example.yaml config.yaml        # edit audit_dir if you want it elsewhere
pip install -e .
python scripts/install_hooks.py           # installs BOTH hooks, idempotent
# open /hooks in Claude Code (or restart it), then:
claude-audit                              # the TUI
~/.claude/guard/guard-ctl.sh list         # your clearance registry (empty at first)
```

From this point: every command Claude runs is logged, and the first time it
touches anything credential-shaped it is blocked and instructed to ask you.

---

## The audit hook

Each bash command produces one log entry:

```
[2026-04-06T01:22:38Z] [sid:00000000-1111-2222-3333-444444444444] [dir:/home/user/dev/my-project]
> Check git status
$ git status
```

| Field | Meaning |
|---|---|
| timestamp | UTC ISO 8601, time the hook fired (before execution) |
| `sid` | Claude session ID — unique per `claude` invocation, shared by all sub-agents of that session |
| `dir` | working directory at execution time |
| `>` line | Claude's own natural-language description of the command (from the tool call) |
| `$` line | the actual command |

Every field stays on one line: newlines, tabs and carriage returns are written as `\n`,
`\t`, `\r`, and any other control character as `\xNN`. This is a security property,
not tidiness. The format is line-oriented and readers look for header lines, so a raw
newline in a command could forge a whole entry, with any session id, or swallow the
next real one. The escaping is the same as `agent-audit`'s, so logs from both writers
read the same way.

- Logs live at `~/.claude/audit/<project-name>.log`, one file per project
  (project = the `~/.claude/projects/` slug of the working directory).
- Writes happen under an exclusive `flock`, so multiple Claude instances (or a
  main agent plus sub-agents) in the same project never interleave entries.
  Without `flock` installed the hook still works; only concurrent same-project
  writers may interleave.
- The hook never blocks anything — it observes. Blocking is the guard's job.

---

## The credential clearance guard

### The model

Every credential your agent might touch is in exactly one state:

| Status | Meaning |
|--------|---------|
| **permanent** | An account you created *for* the agent (its own service accounts, deploy keys). Usable freely; revocable anytime. |
| **one-time** | You allow a single use. The grant is consumed by the next matching call and gone. |
| **denied** | "No clearance" — stored; every future attempt is auto-blocked citing your decision. |
| *(unknown)* | Anything not yet decided. Blocked with instructions for the agent to STOP and ask you. |

Nothing is pre-seeded: **each credential negotiates on its first use.** When
the guard blocks an unknown credential, the agent is instructed to ask you
with exactly four options — *Permanent clearance / One time only / No
clearance / Chat about this credential* — and to record your answer via
`guard-ctl.sh` before retrying. The conversation looks like this in practice:

```
agent:  [tries `cat ~/.config/gh/hosts.yml`]
guard:  CREDENTIAL GUARD: 'file:~/.config/gh/hosts.yml' has no clearance yet. STOP. Ask the user…
agent:  [asks you the four-way question]
you:    "One time only"
agent:  ~/.claude/guard/guard-ctl.sh grant-once 'file:~/.config/gh/hosts.yml' 'inspect gh auth'
agent:  [retries — grant is consumed, call proceeds; next time it must ask again]
```

Two rules of engagement for agents, learned the hard way:

1. **Verify before you vouch.** When asking the owner about a credential,
   state only what you have *verified* (e.g. the file's actual `user` field),
   never what you assume it is. A grant obtained under a wrong description is
   not consent.
2. **Never carry credential paths from conversation history.** Re-resolve the
   identity you need from the current skill/`guard-ctl check` each time —
   stale history is how the wrong credential comes back.

### What it detects

Six detection branches, each producing canonical credential ids:

| # | Branch | Example trigger | Credential id |
|---|---|---|---|
| 1 | Credential files | `cat ~/.config/gitea/credentials.json` | `file:/home/you/.config/gitea/credentials.json` |
| 2 | SSH identities | `ssh user@10.0.0.5 uptime` | `ssh:user@10.0.0.5` |
| 3 | Token-bearing git remotes | `git push` where origin is `https://bot:tok@git.host/r.git` | `gitea:bot@git.host` |
| 4 | Managed secret stores | `docker exec c cat /opt/nas/secrets/api_key` | `nas-secret:api_key` |
| 5 | Inline URL userinfo, ANY command | `curl https://bot:tok@git.host/api` | `gitea:bot@git.host` (same as #3, deduplicated) |
| 6 | Literal auth headers | `curl -H "Authorization: Bearer abc123" https://api.host/x` | `header:api.host` |

Details that matter:

- **Branch 1** knows the classic locations (`~/.ssh/*` private keys, `*.pem`,
  `~/.netrc`, `~/.aws/*`, `~/.docker/config.json`,
  `~/.config/{gh,gcloud,gitea}/*`, `~/.claude/.credentials.json`) plus a
  generic `*credential*`/`*token*`/`*secret*` filename heuristic under
  `$HOME`. Well-known fragments match even when the path is spelled by string
  concatenation (`os.environ["HOME"] + "/.config/gh/hosts.yml"`).
- **Branch 2** fires for `ssh`/`scp`/`rsync`/`sftp` invocations — one id per
  `user@host` or alias. Prose that merely *mentions* ssh does not trigger;
  alias form must sit at a command position.
- **Branch 4** matches secret-store paths **anywhere in the text, including
  inside quoted `ssh`/`docker exec` command strings**. The secret lives
  host-side, but the decision to read it is made locally — so it needs its own
  clearance, independent of the ssh clearance that carries it. This lets you
  clear SSH to a box while still gating individual secrets on that box.
- **Branch 5** closes the non-git half of token-in-URL: curl/wget/pip/anything.
  It emits the same id scheme as branch 3, and duplicates collapse, so one
  grant covers both spellings and you are asked once per credential, not once
  per detection path.
- **Branch 6** only fires on **literal** header values. Variable-carried
  tokens — `$TOKEN`, `${T}`, and the escaped `\$T` inside quoted remote-exec
  strings — deliberately pass: whatever filled that variable was already gated
  by branch 1 or 4. This keeps the ubiquitous
  `-H "x-api-key: $KEY"` pattern friction-free while catching pasted secrets.

Together, branches 4–6 are the **skill-supplied credential gate**: a token or
secret path that reaches the agent via a skill, a memory file, or its own
conversation history still resolves against the registry, and anything you
never cleared prompts you — regardless of provenance.

**Exempt** (credential-shaped but not credentials): public keys (`*.pub`),
`known_hosts`, `allowed_signers`, `authorized_keys`, `~/.ssh/config`, the
guard's own files, and `/tmp/claude-*` scratch paths. `guard-ctl.sh`
invocations themselves are skipped, but **only when the command is solely a
guard-ctl call**: the match is anchored at the front, and any second line or
shell metacharacter that could chain another command (`;`, `&&`, `||`, `|`,
`` ` ``, `$(…)`, redirection) disqualifies the skip — so a `guard-ctl.sh … ;
cat ~/.ssh/id_ed25519` prefix cannot smuggle an unguarded command past the
guard.

**Performance**: a fast regex prescan answers the ~99% of calls that touch
nothing credential-shaped in ~15 ms without ever opening the registry.

### Failure modes

| Situation | Behavior |
|---|---|
| Registry fails HMAC or decrypt | **Fail closed** for credential-matching calls; plain commands unaffected; agent told to report tampering |
| One-shot grant file tampered | Grant destroyed unhonored, rejection logged, call denied |
| No registry yet | Everything is *unknown* → blocked with ask-the-owner instructions |
| Headless / non-interactive session | Nobody to ask → unknown credentials stay blocked (fail closed) |

---

## The TUI monitor

### Project selection (startup screen)

- Lists all **active projects** — those whose log was written within the last
  N minutes (configurable, default 10), most-recently-active first
- Multi-checkbox: watch several projects simultaneously

| Key | Action |
|---|---|
| `Space` | toggle project |
| `a` | select / deselect all |
| `r` | refresh list |
| `Enter` | open selected |
| `?` | help |

### Main view (multi-panel)

- One panel per selected project: 1 → full width, 2 → side-by-side, 3+ →
  vertical stack
- **Real-time tail**: new entries appear within ~1 second of Claude running a
  command
- Panel header shows entry count, session count, and how much history is loaded

| Key | Action |
|---|---|
| `/` | live search in the focused panel |
| `s` | session filter (checkbox list of session IDs with counts) |
| `Shift+A` | load ALL history |
| `PgUp` | load more history |
| `r` | back to project selection |
| `q` | quit |
| `?` | help |

---

## The session audit pane

The TUI watches every project at once. The **session audit pane** is the opposite view:
it sits *inside* one Claude Code session, beside the chat, and shows what that session
ran. Type `/audit`:

- every Bash command of the session, subagents included, newest first, with a mark for
  how it ended (✓ ok, ✗ error, ⊘ blocked by a hook, the classifier or you, ◌ running);
- each command **pretty-printed and syntax-highlighted**: pipelines one stage per line,
  `&&` chains split, loop and `if` bodies indented, long argument lists wrapped. The
  formatter is built to change layout only, and is checked against bash itself: over
  155,696 real commands it reformatted 119,063, and bash's own canonical form found
  every one equivalent to the original (the rest were left as they were);
- click a command for its folder, its agent, what Claude wrote just before running it,
  and its output, then **Why did you run this?**: a tool-less fork of the session's own
  conversation answers, with follow-ups, in the pane. **New session** opens a separate,
  full Claude session on the question instead;
- a **Gaps** filter for commands that are in the transcript but missing from the audit
  log (or the reverse), which is where an audit trail breaks.

```
/plugin install session-audit --marketplace MDIB/claude-audit
```

Full documentation: [`session-audit/README.md`](session-audit/README.md).

---

## Installation

Works on **Linux, macOS, and Windows (WSL or Git Bash)**. Everything
user-facing is Python; the hooks are small bash scripts.

### Prerequisites

| Requirement | Linux | macOS | Windows |
|---|---|---|---|
| Python 3.11+ & pip | distro package | `brew install python` | python.org / WSL |
| `jq` | `apt/pacman/dnf install jq` | `brew install jq` | WSL: distro package · Git Bash: ships with recent Git for Windows, else `winget install jqlang.jq` |
| `openssl` (guard only) | preinstalled | preinstalled (LibreSSL ≥3.x is fine) | WSL: preinstalled · Git Bash: ships with Git |
| `flock` (audit only, optional) | preinstalled (util-linux) | `brew install flock` | WSL: preinstalled |
| Claude Code CLI | — | — | — |

### Steps

```bash
# 1. clone + configure (config.yaml is gitignored, never committed)
git clone https://github.com/MDIB/claude-audit.git && cd claude-audit
cp config.example.yaml config.yaml

# 2. python package (registers the `claude-audit` entry point)
pip install -e .

# 3. hooks — preview first if you like
python scripts/install_hooks.py --dry-run
python scripts/install_hooks.py             # --skip-guard / --skip-audit to pick one
```

The installer:

- copies `audit-bash.sh` to `~/.claude/hooks/` (with your `audit_dir`
  substituted)
- sets up `~/.claude/guard/` (0700) — fresh random key file (0600), encrypted
  empty registry, `guard-lib.sh` + `guard-ctl.sh` — and copies
  `credential-guard.sh` to `~/.claude/hooks/`
- non-destructively merges both `PreToolUse` hooks into
  `~/.claude/settings.json`, **guard ordered before audit**; existing hooks
  are preserved
- is **idempotent**: rerun after every `git pull` to refresh the scripts —
  your key, registry, and decisions are never touched

After installing, open `/hooks` in Claude Code (or restart it) to reload.

### Verify

```bash
python -m pytest            # full suite, includes hermetic guard fixtures
bash tests/test_guard.sh    # guard fixtures alone (temp dir, never your real registry)
```

Then in a live session, ask Claude to `cat ~/.config/gh/hosts.yml` — it should
be blocked with clearance instructions.

### Uninstall

Remove the two hook entries from `~/.claude/settings.json`, then delete
`~/.claude/hooks/{audit-bash,credential-guard}.sh` and (if you want the
registry and decision history gone) `~/.claude/guard/` and `~/.claude/audit/`.

---

## Configuration

`config.yaml` (gitignored, copy from `config.example.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `audit_dir` | `~/.claude/audit` | Directory where per-project `.log` files are written |
| `active_threshold_minutes` | `10` | Minutes since last write for a project to count as "active" |
| `default_history_chars` | `50000` | Characters loaded from end of log on panel open (≈150–200 commands) |
| `history_load_step_chars` | `50000` | Additional characters loaded per `PgUp` |

---

## guard-ctl CLI reference

```
~/.claude/guard/guard-ctl.sh <command> [id] [note]
```

| Command | What it does | Notes |
|---|---|---|
| `init` | create an empty registry | refuses to overwrite one that fails verification (exit 3) |
| `list` | show all decisions + pending one-shot grants | current state, human-readable |
| `grant-permanent <id> [note]` | store a permanent clearance | |
| `grant-once <id> [note]` | mint a single-use grant | consumed by the next matching call |
| `deny <id> [note]` | store "no clearance" | future attempts auto-blocked, citing your note |
| `revoke <id>` | remove an id from the registry entirely | also deletes any pending one-shot; id returns to *unknown* |
| `check <id>` | print `permanent`, `denied`, `once-pending`, or `unknown` | read-only — never consumes a one-shot; for skills/agents to pre-verify; exit 3 on registry tamper |
| `verify-log` | verify the HMAC of every `decisions.log` line | exit 4 if any line fails |

Credential ids are the canonical ids the hook derives — see the
[detection table](#what-it-detects). Examples:

```
file:/home/you/.config/my-agent/api-token     ssh:user@10.0.0.5
gitea:svc-bot@gitea.example                    git-ssh:git@github.com
nas-secret:example_token                       header:api.example.host
```

**Auditing your clearances**: the human-readable history is
`~/.claude/guard/decisions.log` — one HMAC-signed line per decision (grants,
denials, revocations, one-shot consumptions, tamper rejections) with
timestamps and your notes:

```
[2026-07-09T00:26:33Z] GRANT permanent :: file:/home/you/.config/svc-bot/gitea-credentials.json :: agent service account | hmac=3fe1…
[2026-07-10T01:12:47Z] CONSUMED one-time grant :: git-ssh:git@github.com | hmac=9ab0…
```

`list` is the current state; the log is the history; `verify-log` proves
nobody edited the history.

---

## Cryptographic design

Everything lives in `~/.claude/guard/` (0700):

| File | Role |
|---|---|
| `.guard.key` | 32 random bytes, base64, 0600 — the "hidden key"; created once by the installer, never rotated automatically |
| `registry.enc` | the registry JSON (`{"version":1,"entries":{...}}`), AES-256-CBC with PBKDF2 key derivation from the key file |
| `registry.enc.hmac` | HMAC-SHA256 of the ciphertext — **verified before every read**; recomputed on **every write** |
| `grants/<slug>.once` | one-shot grants: the HMAC of the credential id itself; a file whose content doesn't verify is destroyed unhonored and the rejection is logged |
| `decisions.log` | append-only audit trail; every line individually HMAC-signed |

Write path is atomic: encrypt to a temp file, HMAC it, `mv` into place — a
crash mid-write can't leave a half-signed registry. Any verification failure
makes credential-matching calls **fail closed** while ordinary commands keep
working, so tampering degrades safety-ward, not open.

**Honest limits.** The hooks run as *your* user; a process running as the
same user can read the key file and, in principle, rewrite the registry
correctly signed. The guard is a **tripwire against unthinking or instructed
misuse, not a jail** for a determined same-user adversary. What it does
guarantee: other users/services can't read or alter decisions; silent
tampering is detected and fails closed; every decision is audit-logged; and an
agent following its harness cannot use a credential you never cleared — no
matter which skill, memory, or conversation suggested it. True process
isolation would need a separate system user — out of scope here.

---

## Recipes

**Onboard a new agent identity** — create the service account yourself, put
its token in a dedicated file, and pre-clear it:

```bash
~/.claude/guard/guard-ctl.sh grant-permanent 'file:~/.config/my-agent/api-token' 'created for the agent 2026-07-10'
```

**Incident: agent used something it shouldn't** — deny it with a note (the
note is shown to the agent on every future attempt), then audit how it got
there:

```bash
~/.claude/guard/guard-ctl.sh deny 'file:~/.config/gitea/credentials.json' 'OWNER token, never'
grep 'gitea/credentials' ~/.claude/audit/*.log     # every command that touched it
```

**Periodic audit** — skim the decision history and verify its integrity:

```bash
~/.claude/guard/guard-ctl.sh list
~/.claude/guard/guard-ctl.sh verify-log
```

**Tamper alarm went off** (`registry failed HMAC/decrypt verification`) —
nothing credential-shaped will run until you look. If you changed the files
yourself, re-`init` after moving the old registry aside; otherwise treat it as
what it looks like.

**Migrating machines** — copy the whole `~/.claude/guard/` directory
(including `.guard.key`) with permissions intact; registry and log verify only
with their original key.

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Guard never fires | Hooks not loaded — open `/hooks` in Claude Code or restart it; check `~/.claude/settings.json` has the `Bash\|Read\|Grep\|Glob` entry |
| A harmless file keeps prompting (e.g. its name contains "credential") | That's the filename heuristic. Either grant it permanently with a note, or add a pattern to `exempt_re` in the hook (and upstream a PR) |
| `Authorization: Bearer $TOKEN` gets blocked | It shouldn't — only *literal* values match branch 6. If it does, the value probably isn't variable-shaped; check the exact command text |
| Two prompts for one credential | Pre-dedup versions did this for token URLs hit by two branches; current hook collapses ids — update + reinstall |
| `guard-ctl check` exits 3 | Registry failed verification — see the tamper recipe above |
| Audit log entries interleave | `flock` missing — install util-linux (Linux) / `brew install flock` (macOS) |

---

## Testing

```bash
python -m pytest            # TUI + config + parser + guard (pytest wrapper)
bash tests/test_guard.sh    # 25 hermetic guard fixtures in a temp CLAUDE_GUARD_DIR
python3 -I session-audit/tests/test_pretty.py   # formatter: layouts + bash equivalence
(cd session-audit && claude plugin test .)      # the pane, on terminal and desktop surfaces
```

The guard fixtures cover: every detection branch, exemptions,
permanent/once/denied/unknown flows, one-shot consumption semantics,
`check` statuses (including that it never consumes a grant), dedup of
multi-branch hits, literal-vs-variable header semantics, fail-closed registry
tampering, and decision-log signature verification. They never touch your
real `~/.claude/guard`.

---

## Project structure

```
claude-audit/
  claude_audit/             # the TUI package
    main.py                 # app entry point
    config.py  parser.py  watcher.py
    screens/                # project picker, multi-panel main view
    widgets/                # project panel, session filter, help overlay
  scripts/
    install_hooks.py        # installer for BOTH hooks (idempotent, --dry-run)
    audit-bash.sh           # audit hook template (__AUDIT_DIR__ substituted on install)
    guard/
      credential-guard.sh   # the guard hook (installed to ~/.claude/hooks/)
      guard-lib.sh          # registry crypto/HMAC primitives (installed to ~/.claude/guard/)
      guard-ctl.sh          # clearance CLI: list/grant-permanent/grant-once/deny/revoke/check/verify-log
  tests/
    test_guard.sh           # hermetic guard fixtures (temp CLAUDE_GUARD_DIR)
    test_guard.py           # pytest wrapper for the above
    test_config.py  test_parser.py  test_tui.py
  session-audit/            # Claude Code mod: the /audit pane (see its README)
    hooks/register.tsx      # pane, /audit command, "why" threads
    scripts/                # audit_session.py (log + transcript join), bash_pretty.py (formatter)
  .claude-plugin/marketplace.json  # lets `/plugin install session-audit --marketplace MDIB/claude-audit` work
  config.example.yaml       # committed config template
  config.yaml               # your local config (gitignored)
```

---

## Dependencies

- [`textual`](https://github.com/Textualize/textual) — TUI framework (8.x)
- [`watchdog`](https://github.com/gorakhargosh/watchdog) — file watching
- [`pyyaml`](https://pyyaml.org/) — config parsing
- `jq`, `openssl`, `flock` — used by the hook scripts (system packages, not Python)

---

## License

MIT
