# session-audit

**Every shell command Claude ran in this session, readable, in a pane beside the chat,
with a "why did you run this?" thread on each one.**

A Claude Code mod (a plugin made of function hooks). Type `/audit` in any session and a
pane opens next to the conversation:

```
 Session audit · 3f2a9c1e · 41 audited                            refresh
 All 41   Failed 2   Gaps 1   Subagents 6
 filter by command or purpose…
 ──────────────────────────────────────────────────────────────────────────
 ✓ 14:22:07 Tail the build job's progress
     cd ~/src/app
     curl -s https://ci.example.invalid/jobs/11 |
       sed -e 's/<[^>]*>/ /g' |
     … 3 more lines
 ✗ 14:21:40 ⤷general-purpose Probe the health endpoint  💬2
     curl -sf https://api.example.invalid/health
 ⊘ 14:20:58 Read the deploy key  NOT AUDITED
     cat ~/.config/example/key.json
```

Commands are **pretty-printed and syntax-highlighted**: pipelines and `&&` chains are
broken one stage per line, `if`/`for`/`while` bodies are indented, and long argument
lists wrap with `\` continuations, keeping each flag next to its value. Click a row (or
Tab to it and press Enter) to open it:

```
 ╭───────────────────────────────────────────────────────────────────────╮
 │ for host in web1 web2; do                                             │
 │   ssh -o BatchMode=yes "$host" 'systemctl is-active app' ||           │
 │     echo "$host down"                                                 │
 │ done                                                                  │
 │ 2026-12-05 14:22:07 · ~/src/app · main thread · log: app.log          │
 │                                                                       │
 │ Said just before                                                      │
 │ The deploy finished; checking both hosts picked up the new unit.      │
 │                                                                       │
 │ Output 2 lines · ok                                                   │
 │ active                                                                │
 │ active                                                                │
 │                                                                       │
 │ [ Why did you run this? ] [ Ask in chat ] [ New session ] [ Copy ]    │
 │                                                                       │
 │ ❯ Why did you run this command, and what were you trying to find out? │
 │ To confirm the restart actually landed on both hosts before telling   │
 │ you the deploy was done: a green CI run does not prove that…          │
 │ Ask a follow-up…                                                      │
 ╰───────────────────────────────────────────────────────────────────────╯
```

## What you can do

| Key | Action | What happens |
|---|---|---|
| click / Enter | open a row | full formatted command, folder, agent, what Claude wrote just before it, its output |
| `w` | **Why did you run this?** | asks Claude in a side thread, inside the pane (see below) |
| | follow-up field | continues that thread; the earlier Q&A is included |
| `a` | **Ask in chat** | puts the question, with the command, in the main prompt box for you to send |
| `n` | **New session** | opens a terminal running `claude --resume <this session> --fork-session` with the question already asked: a full, separate thread with every tool |
| `c` | **Copy** | copies the command exactly as it ran (not the reformatted text) |
| `1` `2` `3` `4` | filters | All · Failed (errored, blocked by a hook, interrupted) · Gaps · Subagents |
| text field | search | matches the command or its stated purpose |
| `r` | refresh | the pane also refreshes by itself shortly after every Bash call |
| `m` | more | loads the next 60 rows |

**Gaps** are the rows worth a second look: a command that is in the transcript but never
reached the audit log (the audit hook failed or was bypassed), or one in the audit log
but no longer in the transcript (the turn was rewound or compacted).

When you switch the main view to a subagent's transcript, the pane follows and shows
only that subagent's commands.

## How "Why did you run this?" works

The question goes to `$.model.fork`: one extra, **tool-less** request over this
session's own conversation, exactly as the main thread last sent it. So the answer
comes from the same context the command was run in, not from a reconstruction, and the
API serves that prefix from its prompt cache. The fork is told to be candid: if the
reason was weak, or the command was unnecessary or risky, it should say so. It cannot
run anything and does not touch the main conversation.

The question is sent along with a fact sheet: the command, its stated purpose, who ran
it (main thread or which subagent), its folder, what Claude wrote just before the call,
and the start of its output.

If the session has nothing to fork yet (just resumed, before its first turn), the
question is answered by a plain completion from the fact sheet alone, and the answer
says so.

Threads are kept per session in the plugin store, so they survive a restart.

**Cost:** each question is one model request billed to the session, like a turn.

## How pretty-printing stays faithful

Formatting a command for display must never change what it appears to do. The
formatter (`scripts/bash_pretty.py`) only inserts breaks bash reads identically:

- a newline in place of a top-level `;`;
- a newline after a trailing `&&`, `||`, `|`, `|&` or `&`;
- a `\`-newline between two words.

It only splits at separators that stand **outside** quotes, `$( )`, `( )`, `${ }`,
`{ …; }` and `[[ ]]`. It knows that `2>&1` and `&>` are redirections, and that a `|`
inside `${var%%|*}` is a pattern. Anything it cannot be sure of comes back unchanged:
heredocs (anywhere in the command), `case`, `select`, `coproc`, and text that does not
parse.

This is checked against bash itself. `scripts/check_pretty.py` wraps the original
and the formatted text each in a function body and compares bash's canonical
`declare -f` output for the two; they must be identical. Run over a large real audit
history (about 155,000 distinct commands), it found **0** differences. The check only
*defines* functions and never runs them. Even so, the script is meant to run in a
read-only, no-network sandbox, in case a logged command closes the brace and
escapes:

```bash
firejail --quiet --noprofile --read-only=/ --read-only=/home --read-only=/var \
         --read-only=/run/user --net=none --private-tmp --private-dev \
  python3 -I scripts/check_pretty.py            # reads ~/.claude/audit/*.log
```

The **Copy** button always copies the original command, never the reformatted text.

## Where the data comes from

```
 ~/.claude/audit/<project>.log   what ran        (written by the audit hook, see ../README.md)
 ~/.claude/projects/…/<sid>.jsonl why and how     (the session transcript)
 …/<sid>/subagents/agent-*.jsonl  subagents        (+ .meta.json: type and task)
                │
                ▼
 scripts/audit_session.py --sid <sid> --transcript <path>   → JSON, newest first
                │
                ▼
 hooks/register.tsx   /audit command · Pane renderer · ask/fork · live refresh
```

The audit log is the source of truth for *what ran*. The transcript adds *why* (the
text Claude wrote just before the call), the tool-use id, which agent ran it, and how
it ended: `ok`, `error`, `blocked` (a hook or permission denied it), `interrupted`, or
`pending` while it runs. The two are matched per command: the transcript command is
escaped exactly as the audit writer escapes it, then compared byte for byte, and the
nearest call in time within five minutes wins.

The helper is read-only, uses only the Python standard library and `grep`, runs
under `python3 -I`, and takes about 0.15 s for a session of a few hundred commands.

## Install

Requirements: Claude Code with mod support (function-hook plugins), `python3`, `grep`,
and the audit hook from this repository writing to `~/.claude/audit/`. Without the
hook, the pane still lists transcript commands, all flagged as gaps.

From this repository's marketplace, at a Claude Code prompt:

```
/plugin install session-audit --marketplace MDIB/claude-audit
```

or from a shell: `claude plugin install session-audit --marketplace MDIB/claude-audit`.

To run it from a checkout instead (edits reload live in an interactive session):

```bash
claude --plugin-dir /path/to/claude-audit/session-audit
# or, for every session, in ~/.claude/settings.json:
#   "env": { "CLAUDE_CODE_PLUGIN_DIRS": "/path/to/claude-audit/session-audit" }
```

### Setting

`terminal`, in `/config`: the command that opens a terminal window and runs the
arguments after it. **New session** uses it. The default is `foot`. Other examples:
`alacritty -e`, `kitty`, `wezterm start --`, `gnome-terminal --`.

## Files

```
session-audit/
  .claude-plugin/plugin.json   manifest (name, userConfig: terminal)
  hooks/hooks.json             names the hooks module
  hooks/register.tsx           the mod: /audit, the pane, asking, refresh
  hooks/register.test.tsx      UI tests (claude plugin test .)
  types/index.d.ts             the pane's state contract
  scripts/audit_session.py     joins audit log + transcript → JSON
  scripts/bash_pretty.py       the formatter
  scripts/check_pretty.py      equivalence check against bash's declare -f
  tests/test_pretty.py         formatter tests (python3 -I tests/test_pretty.py)
```

## Testing

```bash
claude plugin validate .            # manifest, module, types
claude plugin test .                # pane: list, open, ask, follow-up, filter, fallback
python3 -I tests/test_pretty.py     # formatter layouts, each proven equivalent by bash
```

## Privacy

Nothing leaves the machine except the "why" questions, which go to the model the
session already uses. They contain the command, its output head and the
surrounding context, just like the session's own turns. The pane never writes to the
audit log or the transcript.
