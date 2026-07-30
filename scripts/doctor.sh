#!/usr/bin/env bash
# doctor.sh — verify the draft-once skill install, hook wiring and ledger health.
set -uo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETTINGS="${HOME}/.claude/settings.json"
REGISTRY="${DRAFT_ONCE_REGISTRY:-${HOME}/.claude/draft-once/registry.json}"

PASS="\033[32m✓\033[0m"
WARN="\033[33m⚠\033[0m"
FAIL="\033[31m✗\033[0m"

ok=0; warn=0; bad=0

check () {
  local cond="$1" msg="$2" hint="${3:-}"
  if eval "$cond"; then
    printf '%b %s\n' "$PASS" "$msg"
    ok=$((ok+1))
  else
    printf '%b %s\n' "$FAIL" "$msg"
    [ -n "$hint" ] && printf '    hint: %s\n' "$hint"
    bad=$((bad+1))
  fi
}

soft_check () {
  local cond="$1" msg="$2" hint="${3:-}"
  if eval "$cond"; then
    printf '%b %s\n' "$PASS" "$msg"
    ok=$((ok+1))
  else
    printf '%b %s\n' "$WARN" "$msg"
    [ -n "$hint" ] && printf '    hint: %s\n' "$hint"
    warn=$((warn+1))
  fi
}

printf '── draft-once doctor ──\n\n'

check "[ -f '$SKILL_DIR/SKILL.md' ]" "SKILL.md present"
check "[ -f '$SKILL_DIR/references/lifecycle.md' ]" "lifecycle reference present"
check "[ -f '$SKILL_DIR/references/topic-key.md' ]" "topic-key reference present"
check "[ -f '$SKILL_DIR/references/audit-playbook.md' ]" "audit-playbook reference present"
check "[ -f '$SKILL_DIR/scripts/audit-drafts.md' ]" "audit-drafts procedure present"
check "[ -f '$SKILL_DIR/scripts/registry.py' ]" "registry.py present"
check "[ -f '$SKILL_DIR/hooks/pre_draft.py' ]" "pre_draft.py hook present"
check "[ -x '$SKILL_DIR/hooks/pre_draft.py' ]" "pre_draft.py is executable" "chmod +x $SKILL_DIR/hooks/pre_draft.py"

# Behaviour, not just presence: the normaliser must collapse Re:/accents/case.
A="$(python3 "$SKILL_DIR/scripts/registry.py" topic-key --to a@b.pt --subject 'Re: Digitalização de Lâminas' 2>/dev/null)"
B="$(python3 "$SKILL_DIR/scripts/registry.py" topic-key --to a@b.pt --subject 'digitalizacao de laminas' 2>/dev/null)"
check "[ -n '$A' ] && [ '$A' = '$B' ]" "topicKey normalisation collapses Re:/accents/case" \
  "python3 $SKILL_DIR/scripts/registry.py topic-key --to a@b.pt --subject 'Re: X'"

if [ -f "$SETTINGS" ]; then
  if grep -q 'pre_draft.py' "$SETTINGS" 2>/dev/null; then
    printf '%b PreToolUse hook wired in %s\n' "$PASS" "$SETTINGS"
    ok=$((ok+1))
    if grep -q 'mcp__claude_ai_Gmail__create_draft' "$SETTINGS" 2>/dev/null; then
      printf '%b matcher targets mcp__claude_ai_Gmail__create_draft\n' "$PASS"
      ok=$((ok+1))
    else
      printf '%b hook wired but matcher does not mention create_draft\n' "$WARN"
      printf '    hint: bash %s/hooks/install_hook.sh\n' "$SKILL_DIR"
      warn=$((warn+1))
    fi
  else
    printf '%b PreToolUse hook NOT wired (duplicate drafts unguarded)\n' "$WARN"
    printf '    hint: bash %s/hooks/install_hook.sh\n' "$SKILL_DIR"
    warn=$((warn+1))
  fi
else
  printf '%b ~/.claude/settings.json missing (skill works manually, hook disabled)\n' "$WARN"
  warn=$((warn+1))
fi

if [ -f "$REGISTRY" ]; then
  if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if isinstance(d.get('drafts'), list) else 1)" "$REGISTRY" 2>/dev/null; then
    N="$(python3 "$SKILL_DIR/scripts/registry.py" list --status open 2>/dev/null | grep -cv '^(registry empty)$')"
    printf '%b ledger readable: %s (%s open entr%s)\n' "$PASS" "$REGISTRY" "$N" "$([ "$N" = "1" ] && echo y || echo ies)"
    ok=$((ok+1))
  else
    printf '%b ledger at %s is not valid JSON — it will be treated as empty\n' "$WARN" "$REGISTRY"
    printf '    hint: the ledger is only a cache; Gmail is the authority. Safe to delete and rebuild.\n'
    warn=$((warn+1))
  fi
else
  printf '%b no ledger yet at %s (created on first record)\n' "$WARN" "$REGISTRY"
  warn=$((warn+1))
fi

soft_check "[ -z \"\${DRAFT_ONCE_DISABLE:-}\" ]" "DRAFT_ONCE_DISABLE not set (hook active)" \
  "unset DRAFT_ONCE_DISABLE to re-enable the guard"
soft_check "python3 -c 'import re,json,unicodedata,argparse' 2>/dev/null" "python3 stdlib OK"

printf '\n'
printf 'summary: %s pass, %s warn, %s fail\n' "$ok" "$warn" "$bad"
[ "$bad" -eq 0 ]
