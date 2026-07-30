#!/usr/bin/env bash
# run-tests.sh — assert the draft-once PreToolUse hook denies/allows correctly and
# that the registry normalises, records and prunes the way the skill promises.
#
# The fixtures below deliberately contain typographic punctuation (— “ ” ç ã) and
# literal backticks/dollar-ish tokens inside single-quoted strings — that is exactly
# what the normaliser has to chew on. shellcheck reads them as mistakes, so silence
# those two checks for this file only.
# shellcheck disable=SC1112,SC2016
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="$DIR/../hooks/pre_draft.py"
REGPY="$DIR/../scripts/registry.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export DRAFT_ONCE_REGISTRY="$TMP/registry.json"
unset DRAFT_ONCE_DISABLE 2>/dev/null || true

pass=0; fail=0

reg() { python3 "$REGPY" "$@"; }

fresh_registry() { rm -f "$DRAFT_ONCE_REGISTRY"; }

# build_transcript <file> [tool_name ...]
# Emits a genuine user prompt followed by an assistant message carrying one
# tool_use block per tool name, so we can simulate reconnaissance in this turn.
build_transcript() {
  python3 - "$@" <<'PY'
import json, sys
path, names = sys.argv[1], sys.argv[2:]
content = [{"type": "text", "text": "working on it"}]
content += [{"type": "tool_use", "name": n, "input": {}} for n in names]
recs = [
    {"type": "user", "message": {"content": "escreve um email ao Vizcaino"}},
    {"type": "assistant", "message": {"content": content}},
]
with open(path, "w") as f:
    for r in recs:
        f.write(json.dumps(r) + "\n")
PY
}

# run_hook <transcript> <to> <subject> [tool_name]
run_hook() {
  local transcript="$1" to="$2" subject="$3" tool="${4:-mcp__claude_ai_Gmail__create_draft}"
  python3 - "$transcript" "$to" "$subject" "$tool" <<'PY' | python3 "$HOOK" 2>/dev/null
import json, sys
t, to, subject, tool = sys.argv[1:5]
print(json.dumps({
    "tool_name": tool,
    "tool_input": {"to": [to], "subject": subject, "body": "hello"},
    "session_id": "test-session",
    "transcript_path": t,
}))
PY
}

assert_deny() {  # <name> <output>
  if printf '%s' "$2" | grep -q '"permissionDecision": *"deny"'; then
    pass=$((pass+1))
  else
    fail=$((fail+1)); printf '\033[31mFAIL\033[0m %s — expected DENY, got: %s\n' "$1" "${2:-<empty>}"
  fi
}
assert_allow() {  # <name> <output>
  if printf '%s' "$2" | grep -q '"permissionDecision": *"deny"'; then
    fail=$((fail+1)); printf '\033[31mFAIL\033[0m %s — expected ALLOW, got deny\n' "$1"
  else
    pass=$((pass+1))
  fi
}
assert_contains() {  # <name> <haystack> <needle>
  if printf '%s' "$2" | grep -qF "$3"; then
    pass=$((pass+1))
  else
    fail=$((fail+1)); printf '\033[31mFAIL\033[0m %s — missing %s in: %s\n' "$1" "$3" "${2:-<empty>}"
  fi
}
assert_eq() {  # <name> <actual> <expected>
  if [ "$2" = "$3" ]; then
    pass=$((pass+1))
  else
    fail=$((fail+1)); printf '\033[31mFAIL\033[0m %s — expected %s, got %s\n' "$1" "$3" "$2"
  fi
}

DKID='Deep-KID — digitalização de lâminas'
ULSSA='joseramonvizcaino@ulssa.min-saude.pt'
GMAIL='jrvizcaino@gmail.com'

build_transcript "$TMP/recon.jsonl" \
  "mcp__claude_ai_Gmail__list_drafts" "mcp__claude_ai_Gmail__search_threads"
build_transcript "$TMP/recon-list-only.jsonl" "mcp__claude_ai_Gmail__list_drafts"
build_transcript "$TMP/blind.jsonl" "Read"

# ── the hook ───────────────────────────────────────────────────────────────────

# 1-3. registry already holds this topic → deny, naming the draft and the fix
fresh_registry
reg record --draft-id r-8315239189113091624 --to "$ULSSA" --subject "$DKID" >/dev/null
OUT="$(run_hook "$TMP/recon.jsonl" "$ULSSA" "$DKID")"
assert_deny "duplicate-topickey-denies" "$OUT"
assert_contains "deny-names-the-draft-id" "$OUT" "r-8315239189113091624"
assert_contains "deny-points-at-update_draft" "$OUT" "mcp__claude_ai_Gmail__update_draft with id=r-8315239189113091624"

# 4. same subject, DIFFERENT address of the same person → still a duplicate
OUT="$(run_hook "$TMP/recon.jsonl" "$GMAIL" "$DKID")"
assert_deny "sibling-subject-different-address-denies" "$OUT"
assert_contains "sibling-deny-explains-one-email-one-draft" "$OUT" "DIFFERENT"

# 5. Re:-prefixed, accent-stripped variant of the same subject → still a duplicate
OUT="$(run_hook "$TMP/recon.jsonl" "$ULSSA" 'Re: Deep-KID - digitalizacao de laminas')"
assert_deny "normalised-variant-denies" "$OUT"

# 6. entry closed → the slot is free again
reg close --draft-id r-8315239189113091624 --reason sent >/dev/null
OUT="$(run_hook "$TMP/recon.jsonl" "$ULSSA" "$DKID")"
assert_allow "closed-entry-frees-the-slot" "$OUT"

# 7. reconnaissance done, nothing on file → allow
fresh_registry
OUT="$(run_hook "$TMP/recon.jsonl" "erkreg@med.uni-heidelberg.de" "Centre 055 — contract status")"
assert_allow "recon-and-no-match-allows" "$OUT"

# 8. …and the allow registered a pending entry, so the NEXT create is caught
OUT="$(run_hook "$TMP/recon.jsonl" "erkreg@med.uni-heidelberg.de" "Centre 055 — contract status")"
assert_deny "allow-registers-pending-entry" "$OUT"

# 9-11. no reconnaissance in this turn → deny, naming both calls to make
fresh_registry
OUT="$(run_hook "$TMP/blind.jsonl" "$ULSSA" "$DKID")"
assert_deny "no-recon-denies" "$OUT"
assert_contains "blind-deny-names-list_drafts" "$OUT" "mcp__claude_ai_Gmail__list_drafts"
assert_contains "blind-deny-names-search_threads" "$OUT" "mcp__claude_ai_Gmail__search_threads"

# 12. list_drafts alone counts as reconnaissance (search_threads is the second belt)
fresh_registry
OUT="$(run_hook "$TMP/recon-list-only.jsonl" "$ULSSA" "$DKID")"
assert_allow "list_drafts-alone-is-recon" "$OUT"

# 13. a different tool must sail straight through
fresh_registry
reg record --draft-id r-999 --to "$ULSSA" --subject "$DKID" >/dev/null
OUT="$(run_hook "$TMP/recon.jsonl" "$ULSSA" "$DKID" "mcp__claude_ai_Gmail__update_draft")"
assert_allow "non-create-tool-ignored" "$OUT"

# 14. DRAFT_ONCE_DISABLE=1 turns the hook off even on a certain duplicate
OUT="$(DRAFT_ONCE_DISABLE=1 run_hook "$TMP/recon.jsonl" "$ULSSA" "$DKID")"
assert_allow "disable-env-var-bypasses" "$OUT"

# 15. malformed payload → fail open, silently
OUT="$(printf 'not json at all' | python3 "$HOOK" 2>/dev/null)"; RC=$?
assert_allow "invalid-json-fails-open" "$OUT"
assert_eq "invalid-json-exit-code" "$RC" "0"

# 16. a corrupt ledger is an EMPTY ledger, never a crash
printf '{{{ broken' > "$DRAFT_ONCE_REGISTRY"
OUT="$(run_hook "$TMP/recon.jsonl" "$ULSSA" "$DKID")"
assert_allow "corrupt-registry-fails-open" "$OUT"

# ── topicKey normalisation ─────────────────────────────────────────────────────

key() { reg topic-key --to "$1" --subject "$2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["topicKey"])'; }
skey() { reg topic-key --to "$1" --subject "$2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["subjectKey"])'; }

BASE="$(key a@b.pt 'Centre 055 (Porto, adult) — contract status')"
assert_eq "topickey-shape" "$BASE" "a-centre-055-porto-adult-contract-status"
assert_eq "topickey-strips-re" "$(key a@b.pt 'Re: Centre 055 (Porto, adult) — contract status')" "$BASE"
assert_eq "topickey-strips-stacked-fwd" "$(key a@b.pt 'Fwd: RE: Centre 055 (Porto, adult) — contract status')" "$BASE"
assert_eq "topickey-strips-enc-and-counter" "$(key a@b.pt 'ENC: Re[2]: Centre 055 (Porto, adult) — contract status')" "$BASE"
assert_eq "topickey-collapses-case-and-punctuation" "$(key a@b.pt 'CENTRE 055: PORTO, ADULT!! contract   status')" "$BASE"
assert_eq "topickey-strips-pt-accents" "$(key a@b.pt 'digitalização de lâminas')" "$(key a@b.pt 'Digitalizacao de Laminas')"
assert_eq "topickey-ignores-plus-tag" "$(key 'a+erkreg@b.pt' 'Centre 055 (Porto, adult) — contract status')" "$BASE"
assert_eq "subjectkey-matches-across-addresses" "$(skey "$ULSSA" "$DKID")" "$(skey "$GMAIL" 'RE: Deep-KID - Digitalizacao de Laminas')"

# ── the registry ───────────────────────────────────────────────────────────────

fresh_registry
reg record --draft-id r-111 --to "$ULSSA" --subject "$DKID" --thread-id 19fb43f579654020 >/dev/null
assert_eq "record-then-lookup" "$(reg lookup --to "$ULSSA" --subject "$DKID")" "r-111"
assert_eq "lookup-survives-a-reply-prefix" "$(reg lookup --to "$ULSSA" --subject "Re: $DKID")" "r-111"
revisions() { reg list --status all --json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["revisions"])'; }
assert_eq "record-starts-at-revision-1" "$(revisions)" "1"
reg bump --draft-id r-111 >/dev/null
assert_eq "bump-increments-revisions" "$(revisions)" "2"
reg close --draft-id r-111 --reason sent >/dev/null
reg lookup --to "$ULSSA" --subject "$DKID" >/dev/null 2>&1
assert_eq "close-hides-the-entry-from-lookup" "$?" "1"

# record upserts on topicKey — a pending placeholder must not become a second row
fresh_registry
reg record --draft-id pending-abc123 --to "$ULSSA" --subject "$DKID" >/dev/null
reg record --draft-id r-222 --to "$ULSSA" --subject "$DKID" >/dev/null
assert_eq "record-upserts-over-the-placeholder" \
  "$(reg list --status all --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')" "1"

# prune --dry-run must report the stale entry and change absolutely nothing
BEFORE="$(cat "$DRAFT_ONCE_REGISTRY")"
DRY="$(reg prune --live-id r-somethingelse --dry-run)"
assert_contains "prune-dry-run-reports-stale" "$DRY" "r-222"
assert_eq "prune-dry-run-writes-nothing" "$(cat "$DRAFT_ONCE_REGISTRY")" "$BEFORE"
reg prune --live-id r-somethingelse >/dev/null
assert_eq "prune-closes-the-stale-entry" \
  "$(reg list --status open --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')" "0"

# prune with no live ids refuses rather than guessing the whole ledger is dead
reg prune --dry-run >/dev/null 2>&1
assert_eq "prune-without-live-ids-refuses" "$?" "2"

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
