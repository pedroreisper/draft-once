#!/usr/bin/env python3
"""
pre_draft.py — PreToolUse hook for the `draft-once` skill.

Fires on mcp__claude_ai_Gmail__create_draft. Denies the call when a new draft is
the wrong move:

  (a) DUPLICATE — the local registry already holds an OPEN entry covering this
      topic (same thread, same recipient+subject, or same subject at a different
      address). The right move is update_draft on the id we already have.
  (b) BLIND — this turn shows no mcp__claude_ai_Gmail__list_drafts and no
      mcp__claude_ai_Gmail__search_threads call before the create, i.e. nobody
      checked whether a draft (or a sent email) already covers this. That is how
      a mailbox accumulates 31 stale drafts.

Otherwise it allows, and registers the topic so the NEXT create in the same
session finds it. The id it registers is a `pending-…` placeholder; once Gmail
returns the real one, `registry.py record` upserts over it on the same topicKey.

Hook spec (Claude Code PreToolUse hook):
  - Receives JSON on stdin: { tool_name, tool_input, session_id, transcript_path }
  - Prints a JSON decision on stdout:
      {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                              "permissionDecision": "deny"|"allow",
                              "permissionDecisionReason": "..."}}
  - On deny it ALSO writes the reason to stderr and exits 2, so the hook works on
    harnesses that read the exit-code/stderr protocol instead of the JSON one.

Env:
  DRAFT_ONCE_DISABLE=1   turn the hook off entirely.
  DRAFT_ONCE_REGISTRY    override the ledger path (used by the test suite).

FAILS OPEN. Any internal exception → silent allow. A hook that breaks the
workflow is worse than a duplicate draft.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

CREATE_TOOL = "mcp__claude_ai_Gmail__create_draft"
RECON_TOOL_SUFFIXES = ("list_drafts", "search_threads")
SKILL_DIR = Path(__file__).resolve().parent.parent
REGISTRY_PY = SKILL_DIR / "scripts" / "registry.py"


def load_registry_module():
    """Import scripts/registry.py by path — same code as `registry.py record`,
    without paying for a subprocess on every create_draft."""
    spec = importlib.util.spec_from_file_location("draft_once_registry", REGISTRY_PY)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {REGISTRY_PY}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Transcript reconnaissance
# ---------------------------------------------------------------------------
def read_transcript(path: str) -> list[dict]:
    events: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return events


def _current_turn_events(events: list[dict]) -> list[dict]:
    """Slice down to the CURRENT turn — everything after the last genuine user
    prompt (tool-result user events, which start with '<', don't count). A
    list_drafts run for an unrelated question three turns ago is not
    reconnaissance for this draft."""
    last_user = -1
    for i, ev in enumerate(events):
        if ev.get("role") == "user" or ev.get("type") == "user":
            content = ev.get("content") or ev.get("message", {}).get("content")
            if isinstance(content, str) and content.strip() and not content.lstrip().startswith("<"):
                last_user = i
    return events[last_user:] if last_user >= 0 else events


def _tool_names(event: dict) -> list[str]:
    names: list[str] = []
    direct = event.get("name") or event.get("tool_name")
    if isinstance(direct, str):
        names.append(direct)
    content = event.get("content") or event.get("message", {}).get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name")
                if isinstance(name, str):
                    names.append(name)
    return names


def recon_done(events: list[dict]) -> set[str]:
    """Which reconnaissance calls happened in this turn before the create."""
    seen: set[str] = set()
    for ev in _current_turn_events(events):
        for name in _tool_names(ev):
            for suffix in RECON_TOOL_SUFFIXES:
                if name.endswith(suffix):
                    seen.add(suffix)
    return seen


# ---------------------------------------------------------------------------
# Decision messages
# ---------------------------------------------------------------------------
def duplicate_reason(entry: dict, match: str) -> str:
    draft_id = entry.get("draftId", "?")
    subject = entry.get("subject", "") or "(no subject)"
    to = ", ".join(entry.get("to") or []) or "(no recipient)"
    updated = entry.get("updatedAt", "?")
    revisions = entry.get("revisions", 0)
    why = {
        "threadId": "the same thread already has a draft",
        "topicKey": "the same recipient + subject already has a draft",
        "subjectKey": (
            "the same subject already has a draft, addressed to a DIFFERENT "
            "address — one email, one draft: pick the right address and update "
            "that one instead of keeping two variants alive"
        ),
    }.get(match, "an open draft already covers this topic")

    return (
        f"draft-once: refusing to create a second draft — {why}.\n"
        f"  draftId : {draft_id}\n"
        f"  subject : {subject}\n"
        f"  to      : {to}\n"
        f"  updated : {updated} ({revisions} revision(s))\n"
        "One subject, one draft. Do not create a new one: "
        f"use mcp__claude_ai_Gmail__update_draft with id={draft_id} "
        "(the parameter is spelled draftId) and rewrite that draft in place.\n"
        "If this genuinely is a different email, give it a subject that "
        "distinguishes it. If that draft is already sent or dead, close the entry "
        f"first: python3 {REGISTRY_PY} close --draft-id {draft_id} --reason sent|obsolete\n"
        "The registry is only a cache — Gmail is the authority. If the draft no "
        "longer exists in Gmail, close the entry and retry."
    )


def blind_reason(seen: set[str], subject: str) -> str:
    missing = [s for s in RECON_TOOL_SUFFIXES if s not in seen]
    terms = (subject or "").strip() or "<subject terms>"
    return (
        "draft-once: refusing to create a draft blind — this turn has no "
        f"reconnaissance ({', '.join('mcp__claude_ai_Gmail__' + m for m in missing)} "
        "never called before this create_draft). Creating without looking is how a "
        "mailbox ends up with 31 stale drafts.\n"
        "Do this first, in order:\n"
        "  1. mcp__claude_ai_Gmail__list_drafts — paginate with pageToken until a page "
        "comes back empty. Is there already a draft for this recipient / subject / thread?\n"
        f'  2. mcp__claude_ai_Gmail__search_threads with query "in:sent {terms}" — was this '
        "already handled by an email that actually went out? If so, no draft is wanted at all.\n"
        "If either turns up a match, use mcp__claude_ai_Gmail__update_draft with "
        "id=<draftId> (the parameter is spelled draftId) instead of creating. "
        "Only when both come back empty may you create — and then record it with "
        f"python3 {REGISTRY_PY} record --draft-id <id> --to <addr> --subject <subject>\n"
        "Set DRAFT_ONCE_DISABLE=1 to bypass this hook."
    )


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def emit(decision: str, reason: str) -> int:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))
    if decision == "deny":
        # Dual compatibility: harnesses that read exit-code 2 + stderr rather than
        # the JSON decision still get the same block, with the same message.
        print(reason, file=sys.stderr)
        return 2
    return 0


def main() -> int:
    if os.environ.get("DRAFT_ONCE_DISABLE") == "1":
        return 0

    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(payload, dict):
        return 0

    try:
        tool_name = payload.get("tool_name") or payload.get("toolName") or ""
        if not tool_name.endswith("create_draft"):
            return 0

        tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
        if not isinstance(tool_input, dict):
            return 0

        to = tool_input.get("to") or []
        if isinstance(to, str):
            to = [to]
        subject = tool_input.get("subject") or ""
        session_id = payload.get("session_id") or payload.get("sessionId")

        registry = load_registry_module()

        # (a) duplicate — the ledger already covers this topic.
        data = registry.load()
        entry, match = registry.find(data, to, subject)
        if entry:
            return emit("deny", duplicate_reason(entry, match))

        # (b) blind — nobody looked before creating.
        transcript_path = payload.get("transcript_path") or payload.get("transcriptPath")
        if transcript_path and Path(transcript_path).exists():
            seen = recon_done(read_transcript(transcript_path))
            if not seen:
                return emit("deny", blind_reason(seen, subject))
        else:
            # No transcript to inspect: we cannot prove the recon was skipped, so we
            # do not punish it. The registry check above still applies.
            print("[draft-once] no readable transcript; recon check skipped", file=sys.stderr)

        # Allowed — register the topic so the next create in this session finds it.
        key = registry.topic_key(to, subject)
        registry.upsert(data, registry.placeholder_draft_id(key), to, subject,
                        session_id=session_id)
        registry.save(data)
        return emit(
            "allow",
            f"draft-once: no existing draft for '{key}'; reconnaissance done. "
            "Registered as pending — after create_draft returns, run "
            f"python3 {REGISTRY_PY} record --draft-id <real-id> --to <addr> "
            "--subject <subject> to replace the placeholder.",
        )
    except Exception as exc:  # noqa: BLE001 — fail open, always
        print(f"[draft-once] hook error, allowing: {exc}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
