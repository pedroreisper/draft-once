# Audit playbook — the five categories

Classifying an over-full drafts folder. Every draft lands in **exactly one** bucket, in this order (first match wins): **empty → duplicate → superseded → obsolete → live**.

> **HARD RULE: the audit NEVER deletes anything.** It produces a table and a recommendation. Deleting a draft or an email is the user's decision, always. "Consolidate" means: pick the canonical draft, update it with the best content, and **report** the rest as candidates for deletion.

## Step 0 — get the full list

```
mcp__claude_ai_Gmail__list_drafts
  pageSize: 50
  view: DRAFT_VIEW_FULL          # you need the body to detect empty/obsolete
```

Then **keep going**: feed the returned `pageToken` back in until a page comes back with no drafts. The default page size is 20; a 31-draft mailbox looks like it has 20. Half the duplicates live on page 2.

Then reconcile the ledger:

```bash
python3 scripts/registry.py prune --live-ids-file - --dry-run <<< "$LIVE_IDS"
```

---

## 1. Empty

**Test:** `body` and `htmlBody` are both absent, blank, or whitespace-only (a lone signature counts as empty).

**Why it happens:** a `create_draft` that raced ahead of the content, or a composition that was abandoned mid-turn. Three of the five UMIB publication-fee drafts are exactly this.

**Evidence to record:** `body length: 0`.

**Recommendation:** always a deletion candidate. There is nothing to salvage and nothing to merge. Report it; do not delete it.

---

## 2. Duplicate

**Test:** more than one `draftId` shares a `topicKey` **or** a `subjectKey`.

```bash
python3 scripts/registry.py list --status all --json \
  | python3 -c 'import json,sys,collections
d=json.load(sys.stdin); c=collections.Counter(e["subjectKey"] for e in d)
[print(k,v) for k,v in c.items() if v>1]'
```

For drafts not yet in the ledger, derive the key on the fly:

```bash
python3 scripts/registry.py topic-key --to <addr> --subject "<subject>"
```

**Two flavours, both duplicates:**

- **Same recipient, same subject.** Straightforward. Later `updatedAt` usually wins, but read both — the older one is sometimes the better-written one.
- **Same subject, different address, same person.** The Deep-KID pair: `joseramonvizcaino@ulssa.min-saude.pt` and `jrvizcaino@gmail.com`, two different bodies. **One email, one draft.** Decide which address is correct (institutional business → institutional address), merge the better content into that draft, report the other.

**Evidence to record:** the shared key, all colliding `draftId`s, their `updatedAt`s.

**Recommendation:** consolidate. `update_draft` the canonical id with the merged body; report the others as deletion candidates.

---

## 3. Superseded

**Test:** an equivalent message already exists in `in:sent`.

```
mcp__claude_ai_Gmail__search_threads
  query: "in:sent subject:(<distinctive terms>)"
```

Widen when the subject drifted:

```
query: "in:sent to:<recipient> newer_than:1y"
query: "in:sent \"<a verbatim phrase from the draft body>\""
```

**Confirm before classifying.** A sent email with a similar subject is not automatically the same email — read the sent body (`get_thread`) and check it actually discharges the draft's purpose. A sent *"re: your question"* does not supersede a draft that attaches the contract.

**Evidence to record:** the sent message's date, threadId and subject.

**Recommendation:** deletion candidate, and `registry.py close --draft-id <id> --reason sent`. Tell the user *"this was already sent on <date>"* — that is the useful output, not a rewritten draft.

---

## 4. Obsolete

**Test:** the body cites a date, deadline, amount or state that has since passed or been resolved. Read the body and compare against today.

Signals to grep the bodies for:

- explicit dates and deadlines — `até 19/06`, `by 15 March`, `prazo`, `deadline`, `expira`, `vence`
- payment language for something already paid — the IRC draft invoking the 19/06 deadline for a tax that is paid is the canonical example
- event language for an event that has happened — `webinar`, `reunião de`, `submission window`
- `newer_than:` inverted: a draft untouched for months on a time-boxed topic

**Confirm the state, don't infer it.** "The deadline passed" is a claim about the world; check the world (the payment, the calendar, the sent folder) before writing it into the report. A draft about a past deadline may still be live if the obligation was never discharged.

**Evidence to record:** the quoted deadline/date from the body, plus what proves it moot.

**Recommendation:** deletion candidate, and `registry.py close --draft-id <id> --reason obsolete`. If the underlying obligation is still open, it is not obsolete — it is **live and late**, which is a much more useful thing to tell the user.

---

## 5. Live

**Test:** none of the above. A real, current, unsent intention with content in it.

**Evidence to record:** what it is waiting on — the user's decision, a fact not yet available, an attachment.

**Recommendation:** keep. Surface it, with `revisions` and `updatedAt`, so the user can see which live drafts have been sitting there for weeks. A live draft at r7, three months old, is a decision the user has been avoiding — say so.

---

## The report

One table, most actionable first:

| draftId | subject | to | category | evidence | recommendation |
|---|---|---|---|---|---|
| r-88… | Pagamento de taxa de publicação (UMIB) | joana@… | empty | body length 0 | delete candidate |
| r-91… | Deep-KID — digitalização de lâminas | jrvizcaino@gmail.com | duplicate | subjectKey `deep-kid-digitalizacao-de-laminas`, also r-90… to the ULSSA address | merge into r-90…, delete candidate |
| r-77… | IRC 2025 — prazo 19/06 | erica@… | obsolete | body cites 19/06; IRC paid 2026-06-12 | delete candidate |
| r-64… | Centre 055 — contract status | erkreg@… | live | r3, untouched 21 days; waiting on Heidelberg | keep, consider sending |

Close with a one-line count — *"31 drafts: 3 empty, 8 duplicate across 4 topics, 2 superseded, 4 obsolete, 14 live"* — then the consolidation you performed, then the deletion candidates as a plain list of ids for the user to act on.

**And then stop.** The list is the deliverable. The user gives the order.
