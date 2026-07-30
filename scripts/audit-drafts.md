# Procedure — auditing the drafts folder

Run this when the user says "os meus rascunhos", "limpa os rascunhos", "audit my drafts", "too many drafts". Category definitions and queries live in `references/audit-playbook.md`; this file is the running order.

> **HARD RULE: never delete a draft or an email.** This procedure ends in a report. Deletion is the user's decision, always.

---

## 1. Enumerate — exhaustively

```
mcp__claude_ai_Gmail__list_drafts
  pageSize: 50
  view: DRAFT_VIEW_FULL
```

Repeat with the returned `pageToken` **until a page comes back with no drafts**. Do not stop at the first page. Record for each draft: `draftId`, `threadId`, `to`, `subject`, body length, first ~200 chars of body.

## 2. Reconcile the ledger

```bash
python3 scripts/registry.py list --status all
printf '%s\n' <every live draftId from step 1> \
  | python3 scripts/registry.py prune --live-ids-file - --dry-run
```

Ledger entries Gmail no longer returns are stale. Re-run `prune` without `--dry-run` to close them. Gmail is the authority; the ledger is a cache.

## 3. Key every draft

```bash
python3 scripts/registry.py topic-key --to <primary> --subject "<subject>"
```

Group by `subjectKey`. Any group with more than one `draftId` is a duplicate cluster — including clusters that span two addresses of the same person.

## 4. Classify

First match wins, in this order:

1. **empty** — body and htmlBody blank/whitespace-only.
2. **duplicate** — shares a `topicKey` or `subjectKey` with another draft.
3. **superseded** — `search_threads query:"in:sent subject:(<terms>)"` finds an equivalent sent message. Read the sent body before concluding.
4. **obsolete** — the body cites a deadline/date/state that has passed. Verify against the world, not against the body's own tone.
5. **live** — everything else.

## 5. Consolidate the duplicates

For each cluster:

- Choose the **canonical** draft: right thread > right address > best body > most recent.
- Merge the best content from the others into it: `mcp__claude_ai_Gmail__update_draft` with `draftId=<canonical>` and the **complete** merged body (update replaces, it does not append).
- `python3 scripts/registry.py bump --draft-id <canonical>`
- **Report** the non-canonical ids as deletion candidates. Do not delete them.

## 6. Close what is done

```bash
python3 scripts/registry.py close --draft-id <id> --reason sent      # superseded
python3 scripts/registry.py close --draft-id <id> --reason obsolete  # obsolete
```

Ledger-only. The Gmail drafts stay exactly where they are.

## 7. Report

The table from `references/audit-playbook.md` — draftId, subject, to, category, evidence, recommendation — ordered most actionable first. Then:

- one-line counts per category;
- what was consolidated (which id absorbed which);
- the deletion candidates as a plain list of ids;
- the live drafts that have been sitting longest, with `revisions` and age.

Then stop. The user gives the order.
