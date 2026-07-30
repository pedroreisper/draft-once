#!/usr/bin/env python3
"""
registry.py — the local draft ledger for the `draft-once` skill.

Keeps one JSON file (default: ~/.claude/draft-once/registry.json) mapping a
stable `topicKey` to the Gmail draft that already exists for it, so the model can
answer "do I already have a draft for this?" in one local read instead of
paginating the whole mailbox on every turn.

  THE REGISTRY IS A CACHE, NEVER THE TRUTH.
  The Gmail API is the authority. If the registry and Gmail disagree, Gmail wins:
  close/prune the stale entry and re-read from the API. The registry only exists
  to make the lookup fast, not to decide what is real.

Subcommands
-----------
  topic-key  --to X --subject Y                  print topicKey + subjectKey
  lookup     --to X --subject Y [--thread-id T]  print the draftId already on file
  record     --draft-id D --to X --subject Y     upsert an entry (create or refresh)
  bump       --draft-id D                        +1 revision, touch updatedAt
  close      --draft-id D --reason sent|obsolete mark an entry closed
  list       [--status open|closed|all] [--json] enumerate entries
  prune      --live-id D [--live-id D ...]       close entries whose draft is gone
             [--live-ids-file FILE|-] [--dry-run]

Env
---
  DRAFT_ONCE_REGISTRY   override the registry path (used by the test suite)

Exit codes: 0 = ok / found, 1 = not found, 2 = usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

# Reply / forward prefixes, English + Portuguese + the ones Outlook emits.
# Matched repeatedly so "Re: Fwd: RE[2]: …" collapses to the bare subject.
_PREFIX_RE = re.compile(
    r"^\s*(?:re|res|resp|fw|fwd|fwd?d|enc|encaminhar|encaminhada|encaminhado|rv|aw|antw|sv|tr|vs)"
    r"\s*(?:\[\s*\d+\s*\])?\s*[:：]\s*",
    re.I,
)
_SUBJECT_KEY_MAX = 72
_TOPIC_KEY_MAX = 96


# ---------------------------------------------------------------------------
# Normalisation — see references/topic-key.md for the prose version.
# ---------------------------------------------------------------------------
def strip_prefixes(subject: str) -> str:
    """Drop every leading Re:/Fwd:/RE:/ENC:/RES: prefix, however many are stacked."""
    text = subject or ""
    while True:
        stripped = _PREFIX_RE.sub("", text, count=1)
        if stripped == text:
            return text.strip()
        text = stripped


def slugify(text: str) -> str:
    """Lowercase, de-accent, collapse everything non-alphanumeric to single dashes."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")


def subject_key(subject: str) -> str:
    """Stable key for the subject alone — the 'one subject, one draft' half."""
    return slugify(strip_prefixes(subject))[:_SUBJECT_KEY_MAX].strip("-")


def recipient_slug(to: object) -> str:
    """Slug of the PRIMARY recipient's local part (plus-tags dropped)."""
    if isinstance(to, str):
        primary = to
    elif isinstance(to, (list, tuple)) and to:
        primary = str(to[0])
    else:
        primary = ""
    local = primary.strip().split("@", 1)[0].split("+", 1)[0]
    return slugify(local)


def topic_key(to: object, subject: str) -> str:
    """Primary recipient + normalised subject. The registry's primary key."""
    parts = [p for p in (recipient_slug(to), subject_key(subject)) if p]
    return "-".join(parts)[:_TOPIC_KEY_MAX].strip("-")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def placeholder_draft_id(key: str) -> str:
    """Id used when a draft is registered BEFORE Gmail has minted its real id."""
    return "pending-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
def registry_path() -> Path:
    override = os.environ.get("DRAFT_ONCE_REGISTRY")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude" / "draft-once" / "registry.json"


def _empty() -> dict:
    return {"version": SCHEMA_VERSION, "drafts": []}


def load() -> dict:
    """Read the ledger. A missing or corrupt file is an EMPTY ledger, never an error —
    a broken cache must degrade into 'look it up in Gmail', not into a crash."""
    path = registry_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("drafts"), list):
        return _empty()
    data.setdefault("version", SCHEMA_VERSION)
    data["drafts"] = [d for d in data["drafts"] if isinstance(d, dict)]
    return data


def save(data: dict) -> None:
    """Atomic write, so a killed process can never leave a half-written ledger."""
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".registry-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
def find(
    data: dict,
    to: object,
    subject: str,
    thread_id: str | None = None,
    include_closed: bool = False,
) -> tuple[dict | None, str | None]:
    """Return (entry, match_kind) for the first entry that already covers this email.

    Match order, strongest first:
      threadId   — same conversation, no argument possible.
      topicKey   — same recipient AND same normalised subject.
      subjectKey — same subject, DIFFERENT address. This is the Deep-KID case:
                   two drafts of one topic aimed at two addresses of one person.
                   Still a duplicate. One subject, one draft.
    """
    pool = [
        e
        for e in data.get("drafts", [])
        if include_closed or e.get("status", "open") == "open"
    ]
    tkey, skey = topic_key(to, subject), subject_key(subject)

    if thread_id:
        for entry in pool:
            if entry.get("threadId") and entry["threadId"] == thread_id:
                return entry, "threadId"
    if tkey:
        for entry in pool:
            if entry.get("topicKey") == tkey:
                return entry, "topicKey"
    if skey:
        for entry in pool:
            if entry.get("subjectKey") == skey:
                return entry, "subjectKey"
    return None, None


def upsert(
    data: dict,
    draft_id: str,
    to: object,
    subject: str,
    thread_id: str | None = None,
    session_id: str | None = None,
) -> tuple[dict, bool]:
    """Create the entry, or refresh the one that already covers this topic.

    Upsert (not append) is what lets the hook register a `pending-…` placeholder
    before Gmail has minted the real id: the follow-up `record` with the real
    draftId lands on the same topicKey and overwrites the placeholder in place.
    """
    tos = [to] if isinstance(to, str) else [str(t) for t in (to or [])]
    tkey, skey = topic_key(tos, subject), subject_key(subject)

    entry = None
    for candidate in data.setdefault("drafts", []):
        if candidate.get("draftId") == draft_id or (
            tkey and candidate.get("topicKey") == tkey
        ):
            entry = candidate
            break

    created = entry is None
    if created:
        entry = {"createdAt": now_iso(), "revisions": 0}
        data["drafts"].append(entry)

    entry.update(
        {
            "draftId": draft_id,
            "topicKey": tkey,
            "subjectKey": skey,
            "to": tos,
            "subject": subject or "",
            "updatedAt": now_iso(),
            "revisions": int(entry.get("revisions", 0)) + 1,
            "status": "open",
        }
    )
    if thread_id:
        entry["threadId"] = thread_id
    else:
        entry.setdefault("threadId", None)
    if session_id:
        entry["sessionId"] = session_id
    else:
        entry.setdefault("sessionId", None)
    entry.pop("closedReason", None)
    return entry, created


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _by_draft_id(data: dict, draft_id: str) -> dict | None:
    for entry in data.get("drafts", []):
        if entry.get("draftId") == draft_id:
            return entry
    return None


def cmd_topic_key(args: argparse.Namespace) -> int:
    print(json.dumps({
        "topicKey": topic_key(args.to, args.subject),
        "subjectKey": subject_key(args.subject),
    }, ensure_ascii=False))
    return 0


def cmd_lookup(args: argparse.Namespace) -> int:
    entry, kind = find(load(), args.to, args.subject, args.thread_id, args.include_closed)
    if not entry:
        if args.json:
            print(json.dumps({"found": False}))
        return 1
    if args.json:
        print(json.dumps({"found": True, "match": kind, "entry": entry}, ensure_ascii=False))
    else:
        print(entry.get("draftId", ""))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    data = load()
    entry, created = upsert(
        data, args.draft_id, args.to, args.subject, args.thread_id, args.session_id
    )
    save(data)
    print(f"{'recorded' if created else 'refreshed'} {entry['draftId']} → {entry['topicKey']}")
    return 0


def cmd_bump(args: argparse.Namespace) -> int:
    data = load()
    entry = _by_draft_id(data, args.draft_id)
    if not entry:
        print(f"no entry for draftId {args.draft_id}", file=sys.stderr)
        return 1
    entry["revisions"] = int(entry.get("revisions", 0)) + 1
    entry["updatedAt"] = now_iso()
    save(data)
    print(f"bumped {args.draft_id} → revision {entry['revisions']}")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    data = load()
    entry = _by_draft_id(data, args.draft_id)
    if not entry:
        print(f"no entry for draftId {args.draft_id}", file=sys.stderr)
        return 1
    entry["status"] = "closed"
    entry["closedReason"] = args.reason
    entry["updatedAt"] = now_iso()
    save(data)
    print(f"closed {args.draft_id} ({args.reason})")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    entries = load().get("drafts", [])
    if args.status != "all":
        entries = [e for e in entries if e.get("status", "open") == args.status]
    if args.json:
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return 0
    if not entries:
        print("(registry empty)")
        return 0
    for entry in entries:
        print(
            f"{entry.get('draftId','?'):<28} {entry.get('status','open'):<7} "
            f"r{entry.get('revisions',0):<3} {entry.get('topicKey','')}"
        )
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    """Close entries whose draftId no longer exists in Gmail.

    This script cannot talk to Gmail, and that is deliberate — the caller passes
    the ids that mcp__claude_ai_Gmail__list_drafts just returned. Without that
    list there is nothing to compare against, so we refuse rather than guess.
    """
    live = set(args.live_id or [])
    if args.live_ids_file:
        src = sys.stdin if args.live_ids_file == "-" else open(args.live_ids_file, encoding="utf-8")
        try:
            live.update(tok for tok in re.split(r"[\s,]+", src.read()) if tok)
        finally:
            if src is not sys.stdin:
                src.close()
    if not live:
        print(
            "prune needs the live draft ids from mcp__claude_ai_Gmail__list_drafts "
            "(--live-id ID ... or --live-ids-file -); refusing to guess",
            file=sys.stderr,
        )
        return 2

    data = load()
    stale = [
        e
        for e in data.get("drafts", [])
        if e.get("status", "open") == "open"
        and e.get("draftId")
        and not str(e["draftId"]).startswith("pending-")
        and e["draftId"] not in live
    ]
    for entry in stale:
        print(f"stale: {entry.get('draftId')}  {entry.get('topicKey','')}")
    if args.dry_run:
        print(f"{len(stale)} stale entr{'y' if len(stale) == 1 else 'ies'} (dry run — nothing written)")
        return 0
    for entry in stale:
        entry["status"] = "closed"
        entry["closedReason"] = "obsolete"
        entry["updatedAt"] = now_iso()
    if stale:
        save(data)
    print(f"{len(stale)} entr{'y' if len(stale) == 1 else 'ies'} closed")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="registry.py", description=__doc__.split("\n")[1])
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_identity(p: argparse.ArgumentParser) -> None:
        p.add_argument("--to", action="append", required=True, help="recipient (repeatable; first = primary)")
        p.add_argument("--subject", required=True)

    p = sub.add_parser("topic-key", help="print the derived keys and exit")
    add_identity(p)
    p.set_defaults(func=cmd_topic_key)

    p = sub.add_parser("lookup", help="print the draftId already covering this email")
    add_identity(p)
    p.add_argument("--thread-id")
    p.add_argument("--include-closed", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_lookup)

    p = sub.add_parser("record", help="upsert an entry")
    add_identity(p)
    p.add_argument("--draft-id", required=True)
    p.add_argument("--thread-id")
    p.add_argument("--session-id")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("bump", help="+1 revision on an existing entry")
    p.add_argument("--draft-id", required=True)
    p.set_defaults(func=cmd_bump)

    p = sub.add_parser("close", help="mark an entry closed")
    p.add_argument("--draft-id", required=True)
    p.add_argument("--reason", required=True, choices=["sent", "obsolete"])
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("list", help="enumerate entries")
    p.add_argument("--status", default="open", choices=["open", "closed", "all"])
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("prune", help="close entries whose draft no longer exists")
    p.add_argument("--live-id", action="append", help="a draftId that still exists in Gmail (repeatable)")
    p.add_argument("--live-ids-file", help="file (or - for stdin) of live draft ids")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_prune)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
