#!/bin/bash
# Hermetic fixture tests for the credential clearance guard.
# Uses a temp CLAUDE_GUARD_DIR — never touches ~/.claude/guard.
set -u
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOOK="$REPO_ROOT/scripts/guard/credential-guard.sh"
CTL="$REPO_ROOT/scripts/guard/guard-ctl.sh"

export CLAUDE_GUARD_DIR="$(mktemp -d)"
trap 'rm -rf "$CLAUDE_GUARD_DIR"' EXIT
mkdir -p "$CLAUDE_GUARD_DIR/grants"
head -c 32 /dev/urandom | base64 > "$CLAUDE_GUARD_DIR/.guard.key"
chmod 600 "$CLAUDE_GUARD_DIR/.guard.key"
cp "$REPO_ROOT/scripts/guard/guard-lib.sh" "$CLAUDE_GUARD_DIR/"
bash "$CTL" init > /dev/null

pass=0; fail=0

fx() {  # <tool> <command-or-path> -> hook output
    if [[ "$1" == "Bash" ]]; then
        jq -n --arg c "$2" '{tool_name:"Bash", cwd:"/tmp", tool_input:{command:$c}}' | bash "$HOOK"
    else
        jq -n --arg t "$1" --arg p "$2" '{tool_name:$t, cwd:"/tmp", tool_input:{file_path:$p}}' | bash "$HOOK"
    fi
}

expect() {  # <desc> <want:allow|deny:substr> <got>
    local desc="$1" want="$2" got="$3"
    if [[ "$want" == "allow" ]]; then
        if [[ -z "$got" ]]; then echo "PASS: $desc"; ((pass++)); else echo "FAIL: $desc — expected silent allow, got: $got"; ((fail++)); fi
    else
        local sub="${want#deny:}"
        if printf '%s' "$got" | grep -q '"permissionDecision":"deny"' && printf '%s' "$got" | grep -qF "$sub"; then
            echo "PASS: $desc"; ((pass++))
        else
            echo "FAIL: $desc — expected deny containing '$sub', got: ${got:-<empty>}"; ((fail++))
        fi
    fi
}

CRED="$HOME/.config/example-svc/credentials.json"
KEY="$HOME/.ssh/id_test_ed25519"

# 1. plain command untouched
expect "plain ls" allow "$(fx Bash 'ls -la /tmp')"

# 2. credential file via Bash -> unknown -> deny with instructions
expect "cat credentials.json" "deny:no clearance yet" "$(fx Bash "cat $CRED")"

# 3. concatenated-path spelling still caught (known credential dirs match
#    without a home prefix; the generic credential|token|secret heuristic
#    intentionally requires one to limit false positives)
expect "python open concat path" "deny:no clearance yet" "$(fx Bash 'python3 -c "open(home + \"/.config/gh/hosts.yml\")"')"

# 4. Read tool on a private key
expect "Read private key" "deny:no clearance yet" "$(fx Read "$KEY")"

# 5. ssh use-mode (user@host)
expect "ssh user@host" "deny:ssh:tester@10.0.0.1" "$(fx Bash 'ssh -o ConnectTimeout=2 tester@10.0.0.1 uptime')"

# 6. pubkey read is exempt
expect "cat pubkey exempt" allow "$(fx Bash "cat $KEY.pub")"

# 7. prose mention of ssh does not trigger the alias branch
expect "prose ssh mention" allow "$(fx Bash 'curl -d "unknown ssh identity was blocked" https://example.invalid')"

# 8. alias ssh at command position triggers
expect "alias ssh denied" "deny:ssh:myalias" "$(fx Bash 'cd /tmp && ssh myalias true')"

# 9. permanent grant honored
bash "$CTL" grant-permanent "file:$CRED" 'fixture' >/dev/null
expect "permanent cred allowed" allow "$(fx Bash "cat $CRED")"

# 10. one-shot: allow once, deny after
bash "$CTL" grant-once 'ssh:tester@10.0.0.1' 'fixture' >/dev/null
expect "one-shot first use" allow "$(fx Bash 'ssh tester@10.0.0.1 uptime')"
expect "one-shot second use" "deny:no clearance yet" "$(fx Bash 'ssh tester@10.0.0.1 uptime')"

# 11. explicit deny stored and cited
bash "$CTL" deny "file:$KEY" 'fixture' >/dev/null
expect "denied cred cited" "deny:NO CLEARANCE (owner's stored decision)" "$(fx Bash "cat $KEY")"

# 12. revoke returns to unknown
bash "$CTL" revoke "file:$KEY" >/dev/null
expect "revoked back to unknown" "deny:no clearance yet" "$(fx Bash "cat $KEY")"

# 15. managed secret-store path -> nas-secret:<name>, even inside a quoted
#     remote-exec string (skill-supplied credential gate)
expect "nas-secret direct" "deny:nas-secret:example_api_key" \
    "$(fx Bash 'cat /opt/nas/secrets/example_api_key')"
bash "$CTL" grant-permanent 'nas-secret:example_api_key' 'fixture' >/dev/null
expect "nas-secret permanent" allow "$(fx Bash 'cat /opt/nas/secrets/example_api_key')"

# 16. inline URL userinfo without any git verb (curl etc.) -> gitea:<user>@<host>
expect "inline userinfo curl" "deny:gitea:alice@example.host" \
    "$(fx Bash 'curl -fsS https://alice:s3cr3tpw@example.host/api/v1/user')"

# 17. same credential via git verb AND inline URL -> single id, one grant covers it
bash "$CTL" grant-permanent 'gitea:alice@example.host' 'fixture' >/dev/null
expect "git+inline dedup allowed" allow \
    "$(fx Bash 'git clone https://alice:s3cr3tpw@example.host/repo.git /tmp/x')"

# 18. literal Authorization header -> header:<host>; variable-carried allowed
expect "literal bearer denied" "deny:header:api.example.host" \
    "$(fx Bash 'curl -H "Authorization: Bearer abc123literal" https://api.example.host/v1')"
expect "variable bearer allowed" allow \
    "$(fx Bash 'curl -H "Authorization: Bearer $TOKEN" https://api.example.host/v1')"
expect "escaped variable bearer allowed" allow \
    "$(fx Bash 'docker exec c sh -c "curl -H \"Authorization: Bearer \$T\" http://localhost/v1"')"

# 19. literal x-api-key -> header:<host>
expect "literal x-api-key denied" "deny:header:unknown-host" \
    "$(fx Bash 'somecli --header "x-api-key: k3yl1teral"')"

# 20. guard-ctl check reports status without consuming one-shots
bash "$CTL" grant-once 'ssh:checker@10.0.0.9' 'fixture' >/dev/null
if [[ "$(bash "$CTL" check 'ssh:checker@10.0.0.9')" == "once-pending" ]] \
   && [[ "$(bash "$CTL" check 'nas-secret:example_api_key')" == "permanent" ]] \
   && [[ "$(bash "$CTL" check 'nas-secret:never-seen')" == "unknown" ]]; then
    echo "PASS: guard-ctl check statuses"; ((pass++))
else
    echo "FAIL: guard-ctl check statuses"; ((fail++))
fi
expect "one-shot survives check" allow "$(fx Bash 'ssh checker@10.0.0.9 true')"

# 21. guard-ctl self-skip is ONLY for a lone guard-ctl call. A chained or
#     multi-line command that merely starts with guard-ctl must NOT bypass the
#     guard (regression: trailing-chain bypass).
expect "lone guard-ctl call skipped" allow \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh check ssh:x@y')"
expect "guard-ctl + ; chained cred read denied" "deny:no clearance yet" \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh check x; cat ~/.ssh/id_ed25519')"
expect "guard-ctl + && chained ssh denied" "deny:ssh:tester@10.0.0.1" \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh check x && ssh tester@10.0.0.1 uptime')"
expect "guard-ctl + pipe chained cred denied" "deny:no clearance yet" \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh list | cat ~/.ssh/id_ed25519')"
expect "guard-ctl + cmd-subst cred denied" "deny:no clearance yet" \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh check $(cat ~/.ssh/id_ed25519)')"
expect "guard-ctl + newline cred read denied" "deny:no clearance yet" \
    "$(fx Bash '~/.claude/guard/guard-ctl.sh check x
cat ~/.ssh/id_ed25519')"

# 13. tampered registry -> fail closed
printf 'garbage' >> "$CLAUDE_GUARD_DIR/registry.enc"
expect "tampered registry fail-closed" "deny:tampering" "$(fx Bash "cat $KEY")"

# 14. decisions log verifies (before tamper repair the log itself is intact)
if bash "$CTL" verify-log > /dev/null 2>&1; then echo "PASS: decisions.log verifies"; ((pass++)); else echo "FAIL: decisions.log verify"; ((fail++)); fi

echo
echo "RESULT: $pass passed, $fail failed"
exit "$fail"
