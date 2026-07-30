# The draft lifecycle

A draft is not a message. It is a **slot** — one per email you intend to send. The slot is opened once, rewritten as many times as the conversation needs, and closed when the email leaves or the intention dies. It is never duplicated.

## State diagram

```
                    ┌─────────────────────────────────────────────┐
                    │                                             │
                    ▼                                             │
   (nothing)  ──► RECON ──► [match?] ──yes──► OPEN ──update_draft──┘
                    │           │                │
                    │           no               │  (registry.py bump)
                    │           │                │
                    │           ▼                │
                    │      create_draft          │
                    │           │                │
                    │           ▼                │
                    │         OPEN ──────────────┤
                    │                            │
                    │                            ├── user sends ──────► CLOSED (sent)
                    │                            │
                    │                            └── topic dies ──────► CLOSED (obsolete)
                    │
                    └── already in in:sent ─────────────────────────► NOTHING CREATED
                                                                       (report the sent mail)
```

There is no arrow from OPEN back to `create_draft`. That arrow is the bug this skill removes.

## RECON — the entry gate

Every path into the diagram starts here. Three questions, in this order:

1. **Is there already a draft?** `mcp__claude_ai_Gmail__list_drafts`, paginated with `pageToken` until a page comes back empty. Match on thread, on recipient+subject, on subject alone.
2. **Was it already sent?** `mcp__claude_ai_Gmail__search_threads` with `in:sent`. If yes, the correct output is *"this was already sent on <date>"* — not a draft.
3. **What does the ledger say?** `registry.py lookup --to <addr> --subject "<subject>"`. Fast path only; if it disagrees with Gmail, Gmail wins.

The PreToolUse hook denies `create_draft` when steps 1 and 2 are both absent from the turn.

## OPEN — the working state

The draft exists and has an id. Everything the conversation produces for this email goes **into that id**.

- Rewrite with `mcp__claude_ai_Gmail__update_draft` (`draftId` is required).
- `update_draft` **replaces** the fields you pass. Read the current body first, merge, send the complete new body. Never append a v2 under a v1.
- After each update: `registry.py bump --draft-id <id>`. `revisions` is the honest count of how many times this email has been reworked — a draft at r7 that is still unsent is a signal in itself.
- Changing the recipient? Update the same draft. Do **not** open a second one for the other address — that is the Deep-KID failure exactly.

## CLOSED — the two honest exits

| Reason | When | Effect |
|---|---|---|
| `sent` | The user sent it (or an equivalent message now appears in `in:sent`). | Entry stops matching lookups. A future email on the same subject legitimately opens a new slot. |
| `obsolete` | The deadline passed, the invoice was paid, the topic died, the recipient answered and made it moot. | Same. The Gmail draft may still exist — **closing the ledger entry does not delete anything.** |

```bash
python3 scripts/registry.py close --draft-id r-8315239189113091624 --reason sent
```

**Closing is a ledger operation, not a mailbox operation.** It never touches Gmail. If the actual draft should go, the user deletes it — see the hard rule in `SKILL.md`.

## PENDING — the placeholder

`create_draft` returns the id *after* the call, but the hook has to register the topic *before* it, or two creates in one turn both sail through. So the hook writes the entry with `draftId: "pending-<hash>"`.

Reconcile immediately once Gmail answers:

```bash
python3 scripts/registry.py record --draft-id r-8315239189113091624 \
  --to erkreg@med.uni-heidelberg.de \
  --subject "Centre 055 (Porto, adult) — contract status and bulk data entry" \
  --thread-id 19fb43f579654020
```

`record` upserts on `topicKey`, so this overwrites the placeholder rather than adding a row. A `pending-…` id left lying around is harmless (it still blocks duplicates) but useless for `update_draft` — reconcile anyway.

## Drift and repair

The ledger drifts: drafts get sent from the phone, deleted in the web client, edited elsewhere. Repair is cheap and should be routine before an audit:

```bash
# 1. list every live draft id via mcp__claude_ai_Gmail__list_drafts (paginate!)
# 2. show what the ledger thinks is still open that Gmail no longer has
printf '%s\n' "$LIVE_IDS" | python3 scripts/registry.py prune --live-ids-file - --dry-run
# 3. re-run without --dry-run to close them
```

`prune` refuses to run without the live id list. It has no Gmail access of its own, and a ledger that guesses is worse than a ledger that admits it is a cache.

## The one-line version

**Search, then update. Create only when the search comes back empty. Close when the email leaves. Never delete.**
