# draft-once

> A Claude Code skill that governs the **lifecycle** of email drafts. One subject, one draft: before creating, search; if it exists, update. A PreToolUse hook blocks `create_draft` when a draft already covers the topic, or when nobody looked first.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## The pain it solves

A mailbox with **31 drafts** in it. Most written by Claude, over months, one conversation at a time. What's actually in there:

- **A duplicate pair.** Two drafts titled *"Deep-KID — digitalização de lâminas"*, with different bodies — one to `joseramonvizcaino@ulssa.min-saude.pt`, one to `jrvizcaino@gmail.com`. Same person. Same email. Twice.
- **Five drafts on one topic.** All about the UMIB publication fee. **Three of them completely empty** — subject only, no body. A `create_draft` that ran ahead of the content and was never finished.
- **A draft nobody deleted** after the email it was for was actually sent.
- **A draft arguing a dead deadline** — the 19/06 IRC deadline, for a tax that is already paid.

None of that is a writing failure. It is a *container* failure: every conversation reached for `create_draft` instead of asking whether the draft already existed.

> *"gostava que tivesses uma skill de atualizar rascunhos em mails, em vez de estar sempre a produzir novos… não é para acumular centenas de rascunhos que depois vão sendo modificados ao longo das conversas"*

**draft-once** is that skill. It does **not** write your email and it does **not** pick your tone — that's yours, or `humanize-writing`'s, or a brand-voice skill's. It decides *which draft object* the writing goes into.

## The rule

**One subject, one draft. Before you create, search. If it exists, update.**

`update_draft` is the normal path. `create_draft` is the last resort.

Four steps before any `create_draft` — the hook enforces the first two:

1. `mcp__claude_ai_Gmail__list_drafts`, **paginated to exhaustion** (default page size is 20; the duplicate is on page 2).
2. `mcp__claude_ai_Gmail__search_threads` with `in:sent` — if the topic was already handled by an email that went out, no draft is wanted at all.
3. `registry.py lookup` — the local fast path.
4. Match → `update_draft`. Sent → report it. Nothing → `create_draft`, then `registry.py record`.

## Quick demo

```
You: escreve ao Vizcaíno sobre a digitalização de lâminas do Deep-KID

Claude (without draft-once):
  [create_draft to=jrvizcaino@gmail.com subject="Deep-KID — digitalização de lâminas"]
  "Rascunho criado."
  → draft #32. The one from March, to the ULSSA address, is still sitting there.

──────────────────────────────────────────────────────

You: escreve ao Vizcaíno sobre a digitalização de lâminas do Deep-KID

Claude (with draft-once):
  [list_drafts pageSize=50 → page 1 (20), page 2 (11), page 3 (0)]
  [search_threads "in:sent subject:(digitalização lâminas)"  → nothing sent]
  [registry.py lookup                                        → r-9012…]
  [update_draft draftId=r-9012… (full rewritten body)]
  [registry.py bump --draft-id r-9012…]

  "Actualizei o rascunho que já existia (r-9012…, à morada da ULSSA, r4).
   Havia um segundo rascunho do mesmo assunto para o Gmail dele (r-9077…) —
   fundi o melhor conteúdo no primeiro. O r-9077… fica como candidato a apagar;
   dizes tu."
```

Same request. Draft count went from 31→32 in the first case, and stayed at 31 in the second.

## Install

Inspect-then-run:

```bash
git clone https://github.com/pedroreisper/draft-once
cd draft-once
less install.sh           # short, no obfuscation
bash install.sh --hook    # installs skill + wires the PreToolUse hook
```

Or one-liner (trust the URL):

```bash
curl -fsSL https://raw.githubusercontent.com/pedroreisper/draft-once/main/install.sh | bash -s -- --hook
```

Then `/reload` your Claude Code session.

### Manual install

```bash
mkdir -p ~/.claude/skills
git clone https://github.com/pedroreisper/draft-once ~/.claude/skills/draft-once
bash ~/.claude/skills/draft-once/hooks/install_hook.sh
bash ~/.claude/skills/draft-once/scripts/doctor.sh
```

### Uninstall

```bash
bash install.sh --uninstall   # removes the skill; leaves the ledger alone
# remove the PreToolUse hook entry in ~/.claude/settings.json (search for pre_draft.py)
```

Temporarily off: `export DRAFT_ONCE_DISABLE=1`.

## How it works

### The hook

`hooks/pre_draft.py` is a **PreToolUse** hook matched to `mcp__claude_ai_Gmail__create_draft`. It **denies** in two cases:

| Case | Trigger | What the deny says |
|---|---|---|
| **(a) duplicate** | The ledger holds an open entry for this `threadId`, `topicKey`, or `subjectKey` | Names the existing `draftId` and tells you to `update_draft` it |
| **(b) blind** | This turn's transcript has no `list_drafts` and no `search_threads` call before the create | Names the two calls to make, in order |

It **allows** when reconnaissance was done and nothing matched — and registers the topic under a `pending-…` id on the way through, so a second `create_draft` for the same topic later in the session hits case (a).

It **fails open**: any internal exception is a silent allow. A hook that breaks the workflow is worse than a duplicate draft.

### The local registry

`~/.claude/draft-once/registry.json`, one entry per draft:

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

**The registry is a CACHE, never the truth.** The Gmail API is the authority. It exists to turn "do I already have a draft for this?" into one local read instead of a full mailbox sweep. **If the registry and Gmail disagree, Gmail wins** — close or prune the stale entry and re-read from the API.

```bash
python3 scripts/registry.py topic-key --to X --subject Y      # inspect the keys
python3 scripts/registry.py lookup    --to X --subject Y      # print the existing draftId
python3 scripts/registry.py record    --draft-id D --to X --subject Y
python3 scripts/registry.py bump      --draft-id D            # after every update_draft
python3 scripts/registry.py close     --draft-id D --reason sent|obsolete
python3 scripts/registry.py list      --status open|closed|all [--json]
python3 scripts/registry.py prune     --live-ids-file - --dry-run
```

### `topicKey`

Primary recipient's local part + normalised subject: de-accented, lowercased, `Re:`/`Fwd:`/`RE:`/`ENC:`/`RES:` prefixes stripped (however many are stacked), punctuation collapsed to dashes. `subjectKey` is the subject half alone.

All four of these are one key:

- `Deep-KID — digitalização de lâminas`
- `Re: Deep-KID — Digitalização de Lâminas`
- `DEEP-KID: DIGITALIZAÇÃO DE LÂMINAS!!`
- `Deep-KID - digitalizacao de laminas`

**A `subjectKey` match at a different address is still a duplicate** — that is the Deep-KID pair exactly. Full rules in `references/topic-key.md`.

## Audit mode

Trigger: *"os meus rascunhos"*, *"limpa os rascunhos"*, *"audit my drafts"*, *"too many drafts"*. Procedure in `scripts/audit-drafts.md`, queries in `references/audit-playbook.md`.

Every draft goes into exactly one bucket:

| Category | Test |
|---|---|
| **empty** | body and htmlBody blank or whitespace-only |
| **duplicate** | same `topicKey` **or** same `subjectKey` across >1 `draftId` — including one topic aimed at two addresses of the same person |
| **superseded** | an equivalent message exists in `in:sent` |
| **obsolete** | the body cites a date, deadline or state that has passed |
| **live** | none of the above — a real, current, unsent intention |

Output is a table: draftId, subject, recipient, category, evidence, recommendation.

### **HARD RULE: this skill NEVER deletes a draft or an email.**

**Deletion is the user's decision, always.** The skill produces the list; the user gives the order. There is no flag and no phrasing of a request that turns this skill into a deleter.

**Consolidating** means exactly three things:

1. Pick the **canonical** draft (right thread, right address, best body).
2. `update_draft` it with the best content merged in.
3. **Report** the others as *candidates for deletion* — listed, with reasons — and stop.

Complementary rule: **one draft per email.** Never two variants of the same subject for two addresses of the same person. Pick the right address and write one.

## When NOT to use

- **Sending.** This skill never sends. An email goes out only on an explicit instruction from the user.
- **Composing.** It doesn't write the email or choose the register. `humanize-writing` and brand-voice skills own the content; draft-once owns the container.
- **Non-Gmail drafts** (Outlook via MSAL, a `.docx` letter). The lifecycle rule reads fine; the tooling here is Gmail-specific.
- **A genuinely new topic**, with reconnaissance already done. The skill is not a ban on creating — it is a ban on creating *blind*.

## File layout

```
draft-once/
├── SKILL.md                                # main skill spec, loaded by Claude Code
├── README.md                               # this file
├── LICENSE                                 # MIT
├── install.sh                              # installer
├── references/
│   ├── lifecycle.md                        # create → update → close, state diagram
│   ├── topic-key.md                        # normalisation rules + worked examples
│   └── audit-playbook.md                   # the five categories, with queries
├── hooks/
│   ├── pre_draft.py                        # PreToolUse hook on create_draft
│   └── install_hook.sh                     # wires the hook into settings.json
├── scripts/
│   ├── registry.py                         # the local draft ledger CLI
│   ├── audit-drafts.md                     # step-by-step audit procedure
│   └── doctor.sh                           # verify install + hook + ledger
└── tests/
    └── run-tests.sh                        # 36 assertions over hook + registry
```

## Limitations

- **`topicKey` is mechanical, not semantic.** `Deep-KID slides` and `Deep-KID — digitalização de lâminas` are different keys, and the hook will not catch that pair. Reconnaissance catches those; the key catches the repeats.
- **The ledger drifts.** Drafts get sent from the phone or deleted in the web client. Run `prune` before an audit. Gmail is always the authority.
- **The hook reads the session transcript directly.** Format changes in future Claude Code versions may require a small update to `read_transcript()`.
- **Gmail-only.** Outlook/MSAL drafts aren't covered by the tooling.
- **Reconnaissance is checked as "a call happened", not "the call was exhaustive."** A single unpaginated `list_drafts` satisfies the hook but not the rule. The SKILL.md says paginate; the hook cannot verify it.

## Contributing

PRs welcome. Useful additions:

- More reply/forward prefixes for other languages in `strip_prefixes()`.
- An Outlook/MSAL adapter for the same lifecycle.
- Better "superseded" detection — body-similarity against `in:sent`, not just subject matching.

## License

MIT. See `LICENSE`.
