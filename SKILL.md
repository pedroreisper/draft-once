---
name: draft-once
description: Governs the LIFECYCLE of email drafts so the mailbox never accumulates them. One subject, one draft — before creating, search; if it exists, update. Forces list_drafts + in:sent reconnaissance before any create_draft, keeps a local registry of open drafts, and audits an over-full drafts folder into empty / duplicate / superseded / obsolete / live. Use when the user says "escreve um email", "prepara um rascunho", "responde a", "actualiza o rascunho", "os meus rascunhos", "limpa os rascunhos", "draft an email", "update the draft", "audit my drafts", "too many drafts", "too many drafts piling up". NOT a writer — it does not compose the email for you and does not decide tone or register (that is the user's, or humanize-writing's, or a brand-voice skill's job). It decides WHICH draft object the writing goes into, and it NEVER deletes a draft or an email.
license: MIT
metadata:
  version: "1.0.0"
  priority: "9"
  audience: "claude-code"
---

# draft-once — one subject, one draft

Pedro's mailbox holds **31 drafts**. Most of them were written by Claude, over months, one conversation at a time. Among them: two drafts of *"Deep-KID — digitalização de lâminas"*, with different bodies, one to `joseramonvizcaino@ulssa.min-saude.pt` and one to `jrvizcaino@gmail.com` — the same person, twice. Five drafts about the UMIB publication fee, three of them **completely empty**. A draft superseded by an email that was actually sent, which nobody ever deleted. A draft arguing the 19/06 IRC deadline, which passed, for a tax that is already paid.

None of that happened because a draft was written badly. It happened because every conversation reached for `create_draft`.

> *"gostava que tivesses uma skill de atualizar rascunhos em mails, em vez de estar sempre a produzir novos… não é para acumular centenas de rascunhos que depois vão sendo modificados ao longo das conversas"*

This skill is that. It governs the draft's **lifecycle**, not its prose.

## The core rule

**One subject, one draft. Before you create, search. If it exists, update.**

`mcp__claude_ai_Gmail__update_draft` is the normal path. `mcp__claude_ai_Gmail__create_draft` is the last resort — reached only after proving nothing already covers this email.

## The mandatory flow before any `create_draft`

Never call `mcp__claude_ai_Gmail__create_draft` without these four steps. The PreToolUse hook enforces the first two.

1. **`mcp__claude_ai_Gmail__list_drafts`** — paginate with `pageToken` until a page comes back empty. Do not stop at the first page; the duplicate is usually further down. Look for a draft matching this **recipient**, this **subject**, or this **thread**.
2. **`mcp__claude_ai_Gmail__search_threads`** with `in:sent` — e.g. `query: "in:sent subject:(digitalização lâminas)"`. If the topic was already handled by an email that actually went out, **no draft is wanted at all**. Report the sent message instead.
3. **Consult the local registry** — `python3 scripts/registry.py lookup --to <addr> --subject "<subject>"`. One local read instead of a full mailbox sweep.
4. **Decide:**
   - match found → `mcp__claude_ai_Gmail__update_draft` with the existing `draftId`, then `registry.py bump --draft-id <id>`.
   - already sent → tell the user; create nothing.
   - genuinely nothing → `create_draft`, then `registry.py record --draft-id <new-id> --to <addr> --subject "<subject>"`.

### Updating is a rewrite, not an append

`update_draft` replaces the fields you pass. Read the existing draft first (`list_drafts` returns the body with the default `DRAFT_VIEW_FULL`), then send the **complete** new body. Never append a second version underneath the first — that is how a draft becomes two drafts inside one draft.

## The local registry

`~/.claude/draft-once/registry.json`, created and maintained by `scripts/registry.py`. One entry per draft:

```json
{
  "draftId": "r-8315239189113091624",
  "threadId": "19fb43f579654020",
  "topicKey": "erkreg-centre-055-porto-adult-contract-status-and-bulk-data-entry",
  "subjectKey": "centre-055-porto-adult-contract-status-and-bulk-data-entry",
  "to": ["erkreg@med.uni-heidelberg.de"],
  "subject": "Centre 055 (Porto, adult) — contract status and bulk data entry",
  "createdAt": "2026-07-30T18:17:57Z",
  "updatedAt": "2026-07-30T18:17:57Z",
  "revisions": 1,
  "status": "open",
  "sessionId": "899737e2-e67a-420f-a12e-e2a0a39d7a76"
}
```

**THE REGISTRY IS A CACHE, NEVER THE TRUTH.** The Gmail API is the authority. The registry exists only to make the lookup fast — one local read instead of paginating a mailbox. **If the registry and Gmail disagree, Gmail wins**: the entry is stale, not the mailbox. Close it (`registry.py close --draft-id … --reason obsolete`) or prune it, and re-read from the API. Never report a draft's existence, content or status on the registry's word alone.

### `scripts/registry.py`

| Command | What it does |
|---|---|
| `topic-key --to X --subject Y` | print the derived `topicKey` + `subjectKey` |
| `lookup --to X --subject Y [--thread-id T] [--json]` | print the `draftId` already covering this email (exit 1 if none) |
| `record --draft-id D --to X --subject Y [--thread-id T]` | upsert an entry (also replaces a `pending-…` placeholder) |
| `bump --draft-id D` | +1 revision, touch `updatedAt` — run after every `update_draft` |
| `close --draft-id D --reason sent\|obsolete` | mark closed; stops matching future lookups |
| `list [--status open\|closed\|all] [--json]` | enumerate |
| `prune --live-id D … [--dry-run]` | close entries whose `draftId` Gmail no longer returns |

`prune` takes the live ids from `list_drafts` rather than calling Gmail itself — it refuses to guess. Feed it the ids you just listed: `registry.py prune --live-ids-file - --dry-run`.

### `topicKey`

Slug of **primary recipient's local part + normalised subject**: lowercased, de-accented, `Re:`/`Fwd:`/`RE:`/`ENC:`/`RES:` prefixes stripped (however many are stacked), punctuation collapsed to dashes. `subjectKey` is the subject half alone.

`Re: Deep-KID — digitalização de lâminas` and `DEEP-KID: Digitalizacao de Laminas!` collapse to the same key. Full rules and worked examples in `references/topic-key.md`.

A **`subjectKey` match with a different recipient is still a duplicate.** That is exactly the Deep-KID pair. One email, one draft — pick the right address, write one.

## The hook

`hooks/pre_draft.py` is a **PreToolUse** hook matched to `mcp__claude_ai_Gmail__create_draft`. Install with `bash hooks/install_hook.sh`.

It **denies** when:

- **(a) duplicate** — the registry holds an open entry for this thread, this `topicKey`, or this `subjectKey`. The deny names the existing `draftId` and tells you to `update_draft` it.
- **(b) blind** — this turn's transcript contains no `list_drafts` and no `search_threads` call before the `create_draft`. The deny names the two calls to make.

It **allows** when reconnaissance was done and nothing matched — and on the way through it registers the topic under a `pending-…` id, so a second `create_draft` for the same topic later in the session is caught by rule (a). Replace the placeholder with `registry.py record --draft-id <real-id> …` once Gmail returns the real id.

`DRAFT_ONCE_DISABLE=1` turns it off. It **fails open**: any internal exception is a silent allow. A hook that breaks the workflow is worse than a duplicate draft.

## Audit mode

Triggered by "os meus rascunhos", "limpa os rascunhos", "audit my drafts", "too many drafts". Procedure in `scripts/audit-drafts.md`, category-by-category queries in `references/audit-playbook.md`.

List every draft (`list_drafts`, paginated to exhaustion, `DRAFT_VIEW_FULL`) and classify each into exactly one bucket:

| Category | Test |
|---|---|
| **empty** | body and htmlBody blank or whitespace-only. Zero value; nothing to salvage. |
| **duplicate** | same `topicKey` **or** same `subjectKey` across >1 `draftId` — including the same topic aimed at two addresses of one person. |
| **superseded** | an equivalent message exists in `in:sent` — cross-check with `search_threads query:"in:sent subject:(<terms>)"`. |
| **obsolete** | the body cites a date, deadline or state that has passed (a paid invoice, a closed submission window, an expired offer). |
| **live** | none of the above — a real, current, unsent intention. |

Report as a table: draftId, subject, recipient, category, evidence, recommendation.

### **HARD RULE: this skill NEVER deletes a draft or an email.**

**Deletion is the user's decision, always.** The skill produces the list; the user gives the order. There is no flag, no mode and no phrasing of a request that turns this skill into a deleter — if deletion is wanted, the user does it, or explicitly instructs it outside this skill.

**Consolidating** therefore means exactly three things:

1. Pick the **canonical** draft (usually the one on the right thread, to the right address, with the best body).
2. `update_draft` it with the best content merged from the duplicates.
3. **Report** the others as *candidates for deletion* — listed, with reasons — and stop.

## When to use

- **Before any `create_draft`** — always. This is not optional and the hook enforces it.
- **When the user asks for an email** ("escreve um email ao X", "prepara um rascunho", "responde a este") — run the flow, then write.
- **When the user asks to revise** ("actualiza o rascunho", "muda o tom", "acrescenta o anexo") — find the draft, update in place, `bump`.
- **When the drafts folder is over-full** ("os meus rascunhos", "audit my drafts") — audit mode.

## When NOT to use

- **Sending.** This skill never sends. Pedro's rule stands: an email goes out only on an explicit verb from him.
- **Composing.** It does not write the email, choose the register, or fix the Portuguese. That is the user's call, or `humanize-writing`, or a brand-voice skill. draft-once decides *which draft object* the writing lands in.
- **Non-Gmail drafts** (Outlook via MSAL, a `.docx` letter). The lifecycle rule still reads well, but the tooling here is Gmail-specific.
- **A genuinely new topic to a new recipient**, with reconnaissance already done in this turn — that is a legitimate `create_draft`. The skill is not a ban on creating; it is a ban on creating *blind*.

## Interaction with other skills

- **`still-true`** — the registry is a dated snapshot. Before asserting "there is no draft for X", check Gmail, not the ledger. Same discipline, applied to draft state.
- **`resourceful`** — "I couldn't find the draft" is not an answer after one unpaginated `list_drafts`. Paginate to exhaustion first.
- **`did-it-actually`** — after an update, verify the draft actually changed (re-read it), not that `update_draft` returned 200.
- **`humanize-writing`** / brand-voice skills — own the *content*. draft-once owns the *container*. They compose; neither replaces the other.

## Anti-gaming

- The hook checks the transcript for **actual tool calls**, not for a claim that you searched. Saying "I checked the drafts" with no `list_drafts` call in the turn does not count.
- One unpaginated `list_drafts` is not a search. The default page size is 20 and Pedro has 31 drafts — the duplicate is on page 2. Paginate until a page comes back empty.
- A subject that has been reworded to dodge the `topicKey` match is still a duplicate. If the email is the same email, update the draft.
- `close --reason sent|obsolete` exists so a legitimately dead topic can be re-created. Using it to silence the hook and then creating a duplicate anyway defeats the whole skill.

## Reference index

- `references/lifecycle.md` — create → update → close, with the state diagram.
- `references/topic-key.md` — the normalisation rules, with PT accents and Re:/Fwd:/ENC: worked through.
- `references/audit-playbook.md` — the five categories with concrete Gmail queries.
- `scripts/registry.py` — the ledger CLI.
- `scripts/audit-drafts.md` — the step-by-step audit procedure.
- `scripts/doctor.sh` — verifies install + hook wiring + registry health.
- `hooks/pre_draft.py` — the PreToolUse hook.
- `hooks/install_hook.sh` — wires the hook into `~/.claude/settings.json`.
