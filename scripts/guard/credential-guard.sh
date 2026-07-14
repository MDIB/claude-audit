#!/bin/bash
# credential-guard.sh — PreToolUse hook: no credential is read/used without clearance.
#
# Detects credential file access and credential use-modes (ssh identities, token-
# bearing git remotes) in Bash/Read/Grep/Glob calls, then checks the encrypted
# clearance registry (~/.claude/guard/):
#     permanent  -> allow silently
#     denied     -> deny, citing the owner's stored decision
#     one-shot   -> consume the grant and allow (single use)
#     unknown    -> deny with instructions to run the four-way clearance
#                   conversation (permanent / one-time / no clearance / chat)
# Registry tamper or decrypt failure -> fail CLOSED for credential-matching calls.
# Non-matching calls: regex-only fast path, registry never touched, exit 0.

# Data dir override (CLAUDE_GUARD_DIR) keeps tests hermetic.
source "${CLAUDE_GUARD_DIR:-$HOME/.claude/guard}/guard-lib.sh"

input=$(cat)

tool=$(printf '%s' "$input" | jq -r '.tool_name // ""')
case "$tool" in Bash|Read|Grep|Glob) ;; *) exit 0 ;; esac

text=$(printf '%s' "$input" | jq -r '[.tool_input.command, .tool_input.file_path, .tool_input.path, .tool_input.pattern] | map(select(. != null)) | join(" ")')
cwd=$(printf '%s' "$input" | jq -r '.cwd // "."')
[[ -z "$text" ]] && exit 0

# guard-ctl invocations carry credential ids as arguments; skip them — but only
# when the command is SOLELY a guard-ctl call. It must be anchored at the start
# (no chained command in front) AND be the whole command: no second line and no
# shell metacharacter that could smuggle another command after it (; & | `,
# $(...), redirection). Otherwise a "guard-ctl.sh check x; cat ~/.ssh/id_ed25519"
# prefix would skip the entire guard.
if printf '%s' "$text" | grep -qE '^(bash +)?(("?\$?HOME"?|~|/home/[a-zA-Z0-9_-]+)/\.claude/guard/|(\./)?scripts/guard/)guard-ctl\.sh +[a-z-]+'; then
    if [[ "$text" != *$'\n'* ]] \
       && ! printf '%s' "$text" | grep -qE '[;&|`<>]|\$\('; then
        exit 0
    fi
fi

# ---------- fast prescan: bail out cheaply for the ~99% of calls ----------
if ! printf '%s' "$text" | grep -qE '(^|[^a-zA-Z0-9_])(ssh|scp|rsync|sftp)([^a-zA-Z0-9_]|$)|git[^|;&]*(push|fetch|pull|ls-remote|clone)|\.ssh/|\.pem([^a-zA-Z0-9]|$)|\.netrc|\.aws/|\.docker/config|\.config/(gh|gcloud|gitea)/|\.claude/\.credentials|credential|token|secret|://[^:/@[:space:]]+:[^@[:space:]]+@|[Aa]uthorization:|[Xx]-[Aa]pi-[Kk]ey'; then
    exit 0
fi

deny() {
    jq -cn --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$r}}'
    exit 0
}

# ---------- collect canonical credential ids ----------
ids=()

# Exemptions: things that look credential-ish but are not owner credentials.
exempt_re="\.pub([^a-zA-Z0-9]|$)|known_hosts|allowed_signers|authorized_keys|\.ssh/config|\.claude/guard/|\.claude/hooks/|credential-guard|guard-ctl|credentials-policy|/tmp/claude-|tokenize|tokenizer"

# 1) Credential FILE references (paths in the text).
#    Expand ~ and $HOME spellings; canonical ids use absolute paths.
#    Known credential dirs (.ssh/, .config/gitea/, .aws/, ...) match even
#    WITHOUT a home prefix — catches string-concatenated paths like
#    os.environ["HOME"]+"/.config/gitea/credentials.json".
norm=$(printf '%s' "$text" | sed -e "s|\$HOME|$HOME|g" -e "s|~/|$HOME/|g")
known_frag='\.ssh/[a-zA-Z0-9._-]+|[a-zA-Z0-9._-]+\.pem|\.netrc|\.aws/[a-zA-Z0-9._-]+|\.docker/config\.json|\.config/gh/[a-zA-Z0-9._-]+|\.config/gcloud/[a-zA-Z0-9._-]+|\.config/gitea/[a-zA-Z0-9._-]+|\.claude/\.credentials\.json'
while IFS= read -r hit; do
    [[ -z "$hit" ]] && continue
    printf '%s' "$hit" | grep -qE "$exempt_re" && continue
    case "$hit" in
        "$HOME"/*) ids+=("file:$hit") ;;
        *)         ids+=("file:$HOME/${hit#./}") ;;
    esac
done < <({ printf '%s' "$norm" | grep -oE "($HOME/[a-zA-Z0-9._/-]*)?($known_frag)";
           printf '%s' "$norm" | grep -oE "$HOME/[a-zA-Z0-9._/-]*[a-zA-Z0-9._-]*(credential|token|secret)[a-zA-Z0-9._-]*"; } | sort -u)

# 2) SSH-identity use modes: ssh/scp/rsync/sftp invocations -> ssh:<user@host|target>.
if printf '%s' "$text" | grep -qE '(^|[^a-zA-Z0-9_./-])(ssh|scp|rsync|sftp)([^a-zA-Z0-9_]|$)'; then
    tgt=$(printf '%s' "$text" | grep -oE '[a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+' | grep -vE '@noreply|@gitea\.|@github\.|@.*\.(com|org|net)$' | head -1)
    if [[ -n "$tgt" ]]; then
        ids+=("ssh:$tgt")
    else
        # alias form (ssh <alias>): only at a command position (start of command
        # or after ; & | $( ), NOT after a plain space — prose like "the ssh
        # identity failed" must not match. user@host form above stays broad.
        alias_tgt=$(printf '%s' "$text" | grep -oE '(^|[;&|(] *|\$\( *)(ssh|scp|sftp) +(-[a-zA-Z0-9=]+ +)*[a-zA-Z0-9._-]+' | awk '{print $NF}' | head -1)
        [[ -n "$alias_tgt" && "$alias_tgt" != "ssh" && "$alias_tgt" != "scp" && "$alias_tgt" != "sftp" ]] && ids+=("ssh:$alias_tgt")
    fi
fi

# 3) Token-bearing git remotes: git push/fetch/pull/ls-remote/clone -> account id.
if printf '%s' "$text" | grep -qE 'git[^|;&]*(push|fetch|pull|ls-remote|clone)'; then
    url=$(printf '%s' "$text" | grep -oE 'https?://[^ ]+@[^ ]+' | head -1)
    if [[ -z "$url" ]] && command -v git >/dev/null && git -C "$cwd" rev-parse --git-dir >/dev/null 2>&1; then
        url=$(git -C "$cwd" remote get-url origin 2>/dev/null || true)
    fi
    if [[ "$url" =~ ://([^:/@]+):[^@]+@([^/]+) ]]; then
        ids+=("gitea:${BASH_REMATCH[1]}@${BASH_REMATCH[2]}")
    elif [[ "$url" =~ ^([a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+): || "$url" =~ ^ssh:// ]]; then
        ids+=("git-ssh:$(printf '%s' "$url" | sed -E 's|^ssh://||; s|:.*$||')")
    fi
fi

# 4) Managed secret-store paths -> nas-secret:<name>. Matched anywhere in
#    the text, INCLUDING inside quoted ssh/docker-exec command strings — the
#    secret lives host-side, but the decision to read it is made here, so it
#    needs its own clearance independent of the ssh clearance carrying it.
while IFS= read -r name; do
    [[ -z "$name" ]] && continue
    ids+=("nas-secret:$name")
done < <(printf '%s' "$text" | grep -oE '/opt/nas/secrets/[a-zA-Z0-9._-]+' | sed 's|.*/||' | sort -u)

# 5) Inline URL userinfo (scheme://user:secret@host) in ANY command — the
#    git-verb branch above only fires for git; this catches curl/wget/pip/
#    skill-embedded URLs. Emits the same gitea:<user>@<host> id scheme as
#    branch 3 so one owner grant covers both spellings (duplicates collapse
#    below). This is the "credential arrived via a skill" gate: a token the
#    registry has never seen prompts the owner even when a skill supplied it.
while IFS= read -r acct; do
    [[ -z "$acct" ]] && continue
    ids+=("gitea:$acct")
done < <(printf '%s' "$text" | grep -oE 'https?://[^:/@[:space:]]+:[^@[:space:]]+@[a-zA-Z0-9._-]+' \
         | sed -E 's|^https?://([^:/@]+):[^@]*@([a-zA-Z0-9._-]+)$|\1@\2|' | sort -u)

# 6) Literal auth-header material: "Authorization: token|Bearer|Basic <v>" or
#    "x-api-key: <v>" where <v> is a LITERAL — not $VAR / ${VAR} / \$VAR (the
#    escaped form appears inside quoted remote-exec strings). Variable-carried
#    tokens are deliberately allowed: whatever filled the variable was already
#    gated by branch 1 (credential files) or branch 4 (secret stores).
#    Host-scoped id from a URL in the same command, else unknown-host.
if printf '%s' "$text" | grep -qiE "(authorization:[[:space:]]*(token|bearer|basic)[[:space:]]+|x-api-key:[[:space:]]*)[^\$\\\\[:space:]\"'][^[:space:]\"']*"; then
    hh=$(printf '%s' "$text" | grep -oiE 'https?://[a-zA-Z0-9._-]+' | head -1 | sed -E 's|^https?://||')
    ids+=("header:${hh:-unknown-host}")
fi

[[ ${#ids[@]} -eq 0 ]] && exit 0

# Collapse duplicates (e.g. one token-bearing URL hit by branches 3 and 5) so
# the owner is asked once per credential, not once per detection path.
mapfile -t ids < <(printf '%s\n' "${ids[@]}" | sort -u)

# ---------- clearance check ----------
for id in "${ids[@]}"; do
    status=$(registry_status "$id"); rc=$?
    if [[ $rc -eq 2 ]]; then
        deny "CREDENTIAL GUARD: registry failed HMAC/decrypt verification — possible tampering. Refusing all credential use until ~/.claude/guard is repaired. Tell the user."
    fi
    case "$status" in
        permanent) continue ;;
        denied)    deny "CREDENTIAL GUARD: '$id' has NO CLEARANCE (owner's stored decision). Do not retry. If you believe this is needed, discuss it with the user." ;;
        *)  if grant_once_consume "$id"; then continue; fi
            deny "CREDENTIAL GUARD: '$id' has no clearance yet. STOP. Ask the user via AskUserQuestion with exactly these options: 'Permanent clearance', 'One time only', 'No clearance', 'Chat about this credential'. Then run: ~/.claude/guard/guard-ctl.sh {grant-permanent|grant-once|deny} '$id' '<note>' and retry only after a grant. ONLY the main agent, with the human present and answering, may run guard-ctl grants — if you are a subagent or cannot ask the user, STOP and report the block in your final message instead. Also prefer variable-carried tokens (TOKEN=\$(...); -H \"...: \$TOKEN\") over literals in argv. Never work around this guard." ;;
    esac
done

exit 0
