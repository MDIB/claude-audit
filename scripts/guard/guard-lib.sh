#!/bin/bash
# guard-lib.sh — shared registry primitives for the credential clearance guard.
# Sourced by credential-guard.sh (hook) and guard-ctl.sh (CLI).
#
# Data dir (override with CLAUDE_GUARD_DIR, e.g. for hermetic tests):
#   registry.enc       AES-256-CBC (PBKDF2), key file .guard.key (0600)
#   registry.enc.hmac  HMAC-SHA256 sidecar, verified before every read
#   grants/<slug>.once single-use grants, HMAC-signed, deleted on consumption
#   decisions.log      append-only audit of clearance decisions, HMAC-signed lines

GUARD_DIR="${CLAUDE_GUARD_DIR:-$HOME/.claude/guard}"
GUARD_KEY_FILE="$GUARD_DIR/.guard.key"
REGISTRY_ENC="$GUARD_DIR/registry.enc"
REGISTRY_HMAC="$GUARD_DIR/registry.enc.hmac"
GRANTS_DIR="$GUARD_DIR/grants"
DECISIONS_LOG="$GUARD_DIR/decisions.log"

_guard_key() { cat "$GUARD_KEY_FILE"; }

_hmac() {  # stdin -> hex hmac
    openssl dgst -sha256 -hmac "$(_guard_key)" | awk '{print $NF}'
}

# registry_read -> decrypted JSON on stdout; returns 1 on missing, 2 on tamper/decrypt failure
registry_read() {
    [[ -f "$REGISTRY_ENC" ]] || return 1
    [[ -f "$REGISTRY_HMAC" ]] || return 2
    local expect actual
    expect=$(cat "$REGISTRY_HMAC")
    actual=$(_hmac < "$REGISTRY_ENC")
    [[ "$expect" == "$actual" ]] || return 2
    openssl enc -d -aes-256-cbc -pbkdf2 -pass "file:$GUARD_KEY_FILE" -in "$REGISTRY_ENC" 2>/dev/null || return 2
}

# registry_write <json-on-stdin> — atomic: write tmp, hmac, rename
registry_write() {
    local tmp="$REGISTRY_ENC.tmp.$$"
    umask 077
    openssl enc -aes-256-cbc -pbkdf2 -pass "file:$GUARD_KEY_FILE" -out "$tmp" || return 1
    _hmac < "$tmp" > "$REGISTRY_HMAC"
    mv "$tmp" "$REGISTRY_ENC"
}

# cred_slug <id> — filesystem-safe name for grant files
cred_slug() { printf '%s' "$1" | tr -c 'a-zA-Z0-9._-' '_'; }

# registry_status <id> -> prints "permanent"|"denied"|"" ; exit 2 = tamper/decrypt error
registry_status() {
    local json rc
    json=$(registry_read); rc=$?
    [[ $rc -eq 1 ]] && { echo ""; return 0; }   # no registry yet = everything unknown
    [[ $rc -eq 2 ]] && return 2
    printf '%s' "$json" | jq -r --arg id "$1" '.entries[$id].status // ""'
}

# grant_once_consume <id> -> 0 if a valid one-shot grant existed (and was consumed)
grant_once_consume() {
    local f="$GRANTS_DIR/$(cred_slug "$1").once"
    [[ -f "$f" ]] || return 1
    local expect
    expect=$(printf '%s' "$1" | _hmac)
    if [[ "$(cat "$f")" == "$expect" ]]; then
        rm -f "$f"
        log_decision "CONSUMED one-time grant" "$1"
        return 0
    fi
    rm -f "$f"   # invalid/tampered grant: destroy it, do not honor
    log_decision "REJECTED tampered one-time grant" "$1"
    return 1
}

log_decision() {  # <action> <id> [note]
    local line="[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $1 :: $2${3:+ :: $3}"
    local sig
    sig=$(printf '%s' "$line" | _hmac)
    printf '%s | hmac=%s\n' "$line" "$sig" >> "$DECISIONS_LOG"
}
