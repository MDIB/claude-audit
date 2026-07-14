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

entry=$(printf '%s' "$input" | jq -r --arg cwd "$(pwd)" \
  '"[\(now | strftime("%Y-%m-%dT%H:%M:%SZ"))] [sid:\(.session_id // "?")] [dir:\($cwd)]\n> \(.tool_input.description // "(no description)")\n$ \(.tool_input.command)\n"')

if command -v flock >/dev/null 2>&1; then
    ( flock -x 200; printf '%s\n' "$entry" >> "$LOG" ) 200>"$LOCK"
else
    # macOS/BSD have no flock(1); plain append. Concurrent same-project writers
    # may interleave entries — install util-linux flock (brew install flock) to fix.
    printf '%s\n' "$entry" >> "$LOG"
fi
