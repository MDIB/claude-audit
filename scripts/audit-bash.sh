#!/bin/bash
# Claude Code audit hook — installed by scripts/install_hooks.py
# Logs every Bash tool call to $AUDIT_DIR/<project>.log
# Race-condition safe via flock (works with multiple Claude instances/agents/subagents).
#
# This file is the source template. install_hooks.py copies it to ~/.claude/hooks/audit-bash.sh
# substituting AUDIT_DIR from your config.yaml.

AUDIT_DIR="__AUDIT_DIR__"
# CLAUDE_PROJECT_NAME is set by some Claude Code surfaces (subagents, worktrees)
# where $(pwd) would name a temp dir rather than the project.
PROJECT="${CLAUDE_PROJECT_NAME:-$(basename "$(pwd)")}"
LOG="$AUDIT_DIR/$PROJECT.log"
LOCK="$AUDIT_DIR/$PROJECT.lock"

mkdir -p "$AUDIT_DIR"

input=$(cat)

# Every field is escaped onto one line: newline, tab and CR as \n \t \r, any other control
# character as \xNN (the same escaping agent-audit uses). The log is line-oriented and its
# readers look for header lines, so a raw newline in a command could forge a whole entry,
# with any session id, or swallow the next real one.
entry=$(printf '%s' "$input" | jq -r --arg cwd "$(pwd)" '
  def hex2: "0123456789abcdef" as $h | $h[(. / 16 | floor):(. / 16 | floor) + 1] + $h[(. % 16):(. % 16) + 1];
  def esc: tostring | [explode[] |
      if . == 10 then "\\n" elif . == 9 then "\\t" elif . == 13 then "\\r"
      elif . < 32 or . == 127 then "\\x" + hex2
      else [.] | implode end] | join("");
  "[\(now | strftime("%Y-%m-%dT%H:%M:%SZ"))] [sid:\(.session_id // "?" | esc)] [dir:\($cwd | esc)]\n> \(.tool_input.description // "(no description)" | esc)\n$ \(.tool_input.command | esc)\n"')

if command -v flock >/dev/null 2>&1; then
    ( flock -x 200; printf '%s\n' "$entry" >> "$LOG" ) 200>"$LOCK"
else
    # macOS/BSD have no flock(1); plain append. Concurrent same-project writers
    # may interleave entries — install util-linux flock (brew install flock) to fix.
    printf '%s\n' "$entry" >> "$LOG"
fi
