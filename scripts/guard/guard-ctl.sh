#!/bin/bash
# guard-ctl.sh — manage credential clearances.
#
#   guard-ctl.sh init                          create an empty registry
#   guard-ctl.sh list                          show all decisions + pending one-shot grants
#   guard-ctl.sh grant-permanent <id> [note]   store a permanent clearance
#   guard-ctl.sh grant-once <id> [note]        mint a single-use grant (consumed by next matching call)
#   guard-ctl.sh deny <id> [note]              store "no clearance" (auto-block from now on)
#   guard-ctl.sh revoke <id>                   remove an id from the registry entirely
#   guard-ctl.sh check <id>                    print status: permanent|denied|once-pending|unknown
#                                              (for skills/agents to pre-verify before first use)
#   guard-ctl.sh verify-log                    check HMAC signature of every decisions.log line
#
# Credential ids are the canonical ids the hook derives, e.g.:
#   file:~/.config/gitea/credentials.json      ssh:user@10.0.0.5             gitea:svc-bot
#   nas-secret:example_token                   header:api.example.host       git-ssh:git@github.com

set -euo pipefail
source "$(dirname "$0")/guard-lib.sh"

cmd="${1:-}"; id="${2:-}"; note="${3:-}"

require_id() { [[ -n "$id" ]] || { echo "ERROR: credential id required" >&2; exit 1; }; }

ensure_registry() {
    if ! registry_read > /dev/null 2>&1; then
        if [[ -f "$REGISTRY_ENC" ]]; then
            echo "ERROR: registry exists but fails HMAC/decrypt — refusing to overwrite. Investigate tampering." >&2
            exit 3
        fi
        printf '%s' '{"version":1,"entries":{}}' | registry_write
        log_decision "INIT registry" "-"
    fi
}

set_status() {  # <status>
    ensure_registry
    local json
    json=$(registry_read)
    printf '%s' "$json" | jq --arg id "$id" --arg st "$1" --arg note "$note" \
        --arg at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        '.entries[$id] = {status:$st, note:$note, decided_at:$at}' | registry_write
}

case "$cmd" in
    init)
        ensure_registry; echo "registry OK" ;;
    list)
        echo "=== clearances ==="
        registry_read | jq -r '.entries | to_entries[] | "\(.value.status)\t\(.key)\t\(.value.decided_at)\t\(.value.note)"' \
            | column -t -s $'\t' || echo "(no registry yet)"
        echo "=== pending one-shot grants ==="
        ls -1 "$GRANTS_DIR" 2>/dev/null | sed 's/\.once$//' || true ;;
    grant-permanent)
        require_id; set_status permanent
        log_decision "GRANT permanent" "$id" "$note"
        echo "permanent clearance stored: $id" ;;
    grant-once)
        require_id; ensure_registry
        umask 077
        printf '%s' "$id" | _hmac > "$GRANTS_DIR/$(cred_slug "$id").once"
        log_decision "GRANT one-time" "$id" "$note"
        echo "one-time grant minted: $id (consumed by next matching call)" ;;
    deny)
        require_id; set_status denied
        log_decision "DENY (no clearance)" "$id" "$note"
        echo "no-clearance stored: $id" ;;
    revoke)
        require_id; ensure_registry
        registry_read | jq --arg id "$id" 'del(.entries[$id])' | registry_write
        rm -f "$GRANTS_DIR/$(cred_slug "$id").once"
        log_decision "REVOKE" "$id"
        echo "revoked: $id" ;;
    check)
        require_id
        st=$(registry_status "$id") || { echo "ERROR: registry failed HMAC/decrypt verification" >&2; exit 3; }
        if [[ -n "$st" ]]; then
            echo "$st"
        elif [[ -f "$GRANTS_DIR/$(cred_slug "$id").once" ]]; then
            echo "once-pending"
        else
            echo "unknown"
        fi ;;
    verify-log)
        bad=0
        while IFS= read -r line; do
            body="${line% | hmac=*}"; sig="${line##* | hmac=}"
            [[ "$(printf '%s' "$body" | _hmac)" == "$sig" ]] || { echo "TAMPERED: $line"; bad=1; }
        done < "$DECISIONS_LOG"
        [[ $bad -eq 0 ]] && echo "decisions.log: all $(wc -l < "$DECISIONS_LOG") lines verify" || exit 4 ;;
    *)
        grep '^#   guard-ctl' "$0" | sed 's/^# *//'; exit 1 ;;
esac
