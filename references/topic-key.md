# `topicKey` — the normalisation rules

Two drafts are the same draft when a human would say "that's the same email". The `topicKey` is the mechanical approximation of that judgement: a stable slug that survives reply prefixes, capitalisation, Portuguese accents, punctuation and em-dashes.

Implemented in `scripts/registry.py`. Check any subject against it directly:

```bash
python3 scripts/registry.py topic-key --to jrvizcaino@gmail.com \
  --subject "Re: Deep-KID — digitalização de lâminas"
# {"topicKey": "jrvizcaino-deep-kid-digitalizacao-de-laminas",
#  "subjectKey": "deep-kid-digitalizacao-de-laminas"}
```

## The two keys

| Key | Built from | Used for |
|---|---|---|
| `subjectKey` | normalised subject alone | "one subject, one draft" — catches the same topic sent to two addresses |
| `topicKey` | primary recipient's local part + `subjectKey` | the registry's primary key |

Both are stored on every entry. `topicKey` is the strong match; `subjectKey` is the **sibling** match, and a sibling match is still a duplicate.

## The algorithm

Applied in this order:

1. **Strip reply/forward prefixes** from the subject, repeatedly, until none is left.
   Recognised: `Re:` `RE:` `Res:` `Resp:` `Fw:` `Fwd:` `ENC:` `Encaminhada:` `Encaminhar:` `RV:` `AW:` `Antw:` `SV:` `TR:` `VS:`, each optionally with a counter — `Re[2]:`, `RE [3]:` — and any stack of them.
2. **Decompose and de-accent** (Unicode NFKD, drop combining marks): `ã → a`, `ç → c`, `é → e`, `õ → o`, `ü → u`.
3. **Lowercase.**
4. **Collapse every non-alphanumeric run to a single `-`**: spaces, `—`, `–`, `,`, `.`, `:`, `!`, `?`, `(`, `)`, `/`, `'`, `"`.
5. **Trim** leading/trailing dashes; truncate `subjectKey` to 72 chars.
6. **Prefix the recipient**: primary recipient's local part (everything before `@`, with any `+tag` dropped), slugified the same way. Join with `-`, truncate to 96 chars.

## Worked examples

### Prefixes collapse

| Subject | `subjectKey` |
|---|---|
| `Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |
| `Re: Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |
| `RE: Re: Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |
| `Fwd: Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |
| `Re[2]: Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |
| `ENC: Centre 055 (Porto, adult) — contract status` | `centre-055-porto-adult-contract-status` |

### Portuguese accents and case collapse

All four of these are one key — `deep-kid-digitalizacao-de-laminas`:

- `Deep-KID — digitalização de lâminas`
- `Re: Deep-KID — Digitalização de Lâminas`
- `DEEP-KID: DIGITALIZAÇÃO DE LÂMINAS!!`
- `Deep-KID - digitalizacao de laminas`

The last one matters: a colleague replying from a client that strips diacritics must not open a second slot.

### Punctuation is not meaning

`Pagamento de taxa de publicação (UMIB)` and `Pagamento de taxa de publicação — UMIB` and `Pagamento de taxa de publicação: UMIB` all give `pagamento-de-taxa-de-publicacao-umib`. Those five UMIB drafts — three of them empty — are one topic under this rule.

### The sibling case — same subject, two addresses

```
draft A: to joseramonvizcaino@ulssa.min-saude.pt
         subject "Deep-KID — digitalização de lâminas"
         topicKey   joseramonvizcaino-deep-kid-digitalizacao-de-laminas
         subjectKey deep-kid-digitalizacao-de-laminas

draft B: to jrvizcaino@gmail.com
         subject "Deep-KID — digitalização de lâminas"
         topicKey   jrvizcaino-deep-kid-digitalizacao-de-laminas
         subjectKey deep-kid-digitalizacao-de-laminas   ← same
```

Different `topicKey`, **same `subjectKey`**. The registry matches on `subjectKey` too, so the second create is denied. **One email, one draft:** decide which address is right — the institutional one for institutional business, the personal one when the institutional bounces — and write one draft to it.

## What the key deliberately does NOT do

- **No fuzzy matching.** `Deep-KID slides` and `Deep-KID — digitalização de lâminas` are different keys. They may well be the same email; the key will not tell you. Reconnaissance (`list_drafts` read by a human-or-model eye) catches those; the key only catches the mechanical repeats.
- **No body comparison.** Two drafts with identical subjects and wildly different bodies are still one topic. Merge them; do not keep both.
- **No CC/BCC.** Only the primary recipient participates in the key. Changing who is copied does not open a new slot.
- **No thread awareness.** `threadId` is a separate, stronger match, stored alongside and checked first when known.

## Rewording is not an escape hatch

A subject edited only to dodge the key still describes the same email, and creating a second draft for it is exactly the behaviour this skill exists to stop. If it is the same email, update the draft.
