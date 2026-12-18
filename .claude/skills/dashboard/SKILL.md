---
name: dashboard
description: >-
  Operate and maintain a self-hosted Personal Dashboard instance. One skill, four
  workflows: (A) everyday changes through the MCP tools, (B) local data edits
  reconciled with the live server via the sync → rebase → push → sync protocol,
  (C) schema / code-coupled refactors done order-independently, and (D) monthly bank
  statement reconciliation. Use whenever
  you add or change dashboard data, hand-edit the data repo (db/ or storage/), do a
  bulk or vocab/schema change the MCP tools don't cover, or need to reconcile local
  and server data — because the deployed app writes the same data repo and
  auto-commits constantly, so unsynced local and server edits to one file collide.
---

# Dashboard — operating the app and its data safely

## Architecture (read first)

A small Flask app backed by **plain YAML files in git** — no database. Two repos:

- **code repo** — the Flask app: per-domain blueprints (health, shopping, styling,
  expenses, mac, plan), each with its own `model.py` / `service.py` /
  `view.py` / `web.py`. Deploys as a container image.
- **data repo** — `db/**/*.yaml` (the content) + `storage/` (images, records).
  The single source of truth. The host is disposable; data lives in git.

The server has no `git` and no clone: it downloads the data repo through the GitHub
API on boot (`DATA_REPO` owner/name + `DATA_TOKEN`) into a throwaway working copy,
and commits changes back through the API. Without `DATA_REPO` (local development,
`db.example`) the app uses the local folders and syncs nothing.

**Privacy boundary — hard rule.** The code repo is public and meant to be forked.
Nothing personal or private goes into it: no names, health/financial details,
addresses, accounts, credentials, real item/task/entry keys, personal paths, or
example data drawn from a real instance — not in code, tests, comments, error
messages, docs, skills, or commit messages. Anything personal lives only in the
private data repo. Before committing to the code repo, scan the diff for leaks.

Writes go through a thin service layer exposed as **MCP tools**. A `check` command
renders every page locally (no server, no API) and is the fastest way to validate
data after any change.

## The core hazard: two writers, one data repo

1. **The deployed server** — every MCP/UI write changes the server's working copy,
   and the server **commits it through the API** 10 s after the last write (at most
   30 s after the first) and once more on shutdown. The remote branch moves on its
   own, constantly; a local checkout is almost always **behind**.
2. **Local hand-edits** — direct edits to `db/**/*.yaml`.

The server never force-pushes. If the branch moved under it, it makes a **merge
commit**: a file changed on one side takes that side; `*.jsonl` changed on both
sides keeps both sides' lines; any other file changed on both sides keeps **the
remote (your pushed) version**, and the server's version survives only in history
(the merge's second parent), named in the `data_sync` result. So interleaving is no
longer destructive, but it still loses the server's edit to that file from the live
data. **Don't edit locally while MCP writes to the same files are in flight, and
never force-push the data repo.** A hard kill (OOM, crash) loses writes that were not
yet committed (at most about 30 s worth).

---

## Workflow A — everyday changes via the MCP tools

The normal path. Prefer it for anything the tools express.

- **Reads (always safe, anytime):** `report`, `profile`, `item_get`, `item_list`,
  `plan_tree`, `plan_days`, `plan_quarter`, `styling_*` reads.
- **Writes:** `item_*`, `plan_*` (add, edit, move and remove epics, tasks, sessions and key results; check),
  `styling_*`.
- MCP writes land on the **server's** working copy and are committed by the
  server's timer. To make them durable immediately (and before any local editing),
  call `data_sync`. Each domain also has per-domain skills for the richer workflows
  (adding health items with sourced nutrition, styling research, plan
  conventions) — use those for the domain rules.

Gotcha: the MCP plan session tools name the date field `date_` (trailing underscore);
the YAML files on disk use `date`. Same concept, two surfaces — don't mix them.

## Workflow B — local data edits, reconciled with the server

Use when a change needs direct file edits (something the tools can't do, a bulk
rewrite, or a model/schema-coupled change). Run from the data repo, **in order**:

1. **Sync the server FIRST.** Call `data_sync` so the server commits its pending
   writes. It reports the commit it ended on (`pushed … as <sha>`,
   `up to date at <sha>`, `pulled …`, `merged …`); `sync FAILED` or `sync deferred`
   means it is not on the remote yet, so stop and retry.
2. **Stop all MCP writes** for the duration (no `item_*`/`plan_*`/
   `styling_*` writes).
3. **Fetch + rebase, edit, commit, push.** `git fetch origin` →
   `git pull --rebase origin main` (being behind by many of the server's
   auto-commits is normal) → make the edits → commit → `git push`.
   - **Conflicts:** the server re-serializes YAML (field order, image lines), so a
     file you touched may conflict. Resolve by re-applying *your intended change* on
     top of the server's current serialization — don't blindly take a whole side.
   - **Never force-push** — it discards the server's auto-committed data.
4. **Make the server sync — whoever pushes, every time.** There is deliberately no
   webhook: a local push does NOT reach the live copy until the server syncs, and a
   tool write in that window that touches the same file keeps the remote version and
   leaves its own only in history. Right after `git push`, call `data_sync` and check
   it reports `pulled …` (or `up to date at` your commit's sha). If your session's
   tool list predates `data_sync`, reconnect the dashboard connector first.
5. **Resume MCP writes** only after step 4 succeeds, and **verify:**
   `git log --oneline -5` + `git status` (your commit is on the remote, tree clean)
   and `check` the touched domains (they report OK, not validation errors). Reload
   the live page if relevant.

## Workflow C — schema / code-coupled refactors

When a data change is coupled to a **code** change (adding or removing a model
field), code and data deploy on **different paths** (image rebuild vs. data-repo
pull) and can land out of order. Models reject unknown keys (`extra='forbid'`) and
missing required keys — so a mismatched code/data pair crashes loading.

Make the transition **order-independent** instead of trusting timing:

- **Adding a field** → give it a **default** so old data (without it) still loads.
  Deploy the **code first**, confirm it is live by calling the `version` MCP tool
  until it returns the new commit sha, then migrate the data (Workflow B) — old
  server code would reject data carrying the new key.
- **Removing a field** → first ship a release that makes it optional-with-default
  and stops *reading* it; once no data carries it, a later release deletes the
  field.

Either direction, neither deploy order can crash on the other's data.

**Keep the example data in step.** `db.example/` is what a fresh fork starts from.
Any schema change updates it in the same commit, and it must pass
`DB_ROOT=db.example check` alongside your real data — placeholders only, nothing
from a real instance.

---

## Deploys — the host has no disk

Every boot downloads the data repo afresh, so anything the server has not
committed is lost if the old container dies without a clean shutdown. A normal
deploy sends SIGTERM, and the server commits its pending changes before exiting.
While a deploy rolls over, both containers may commit; their commits merge rather
than overwrite each other.

- **`data_sync` before every code push, and again once the deploy is live**
  (`version` shows the new sha).
- **If `data_sync` reports FAILED, never deploy.** Fix the cause (token expired or
  lacking Contents write, GitHub down) first; a deploy would drop the pending state.
- After a deploy that changes how transactions are keyed or stored, pull and check
  the row count and timestamp format; if a stale merge brought old rows back,
  rebuild from the inbox.

## Transactions — the inbox is the source, the ledger is derived

- **Every channel lands in the messaging inbox:** the SMS relay, forwarded bank
  emails (the email worker), the wallet endpoint, and manual entries sent through
  `messaging_ingest` with a source of their own. Patterns in
  `db/transactions/patterns.yaml` turn inbox messages into transactions; categories,
  notes, refund pairing and settlement are derived live by the ledger.
- **Never hand-edit transaction rows.** Fix the pattern, card, counterparty or
  category rule, then rebuild with `service.backfill(config, rebuild=True)`
  (Workflow B). A rebuild keeps per-transaction overrides (category, description,
  note, settled), so it is always safe to rerun.
- **A missing transaction is an inbox gap, not a ledger edit.** Ingest the message
  (with its real `sent_at`) and let the patterns record it; dedup drops it if a
  bank message for the same movement already exists.
- **Category assignment for a description** goes through
  `service.assign_vendor(config, description, rules)` inside Workflow B, never a
  hand-written rule file.

## Workflow D — monthly statement reconciliation

SMS and email give near-real-time numbers but miss some movements (salaries, card
purchases the bank never texted). Each month's bank statements fill those gaps.

**Today (manual):**

1. Unlock the month's statement PDFs locally.
2. `dash transactions statement-lines <folders…>` prints every parsed line as JSON.
3. Reconcile against the ledger: a statement line with no transaction on the same
   account for the same amount within ±3 days is missing.
4. Ingest each missing line as an inbox message (source `statement`) so a rebuild
   keeps it, then rebuild (Workflow B).

**Target (fully automated, no AI):**

1. The bank's statement email is forwarded to the ingest address like the alert
   emails; the email worker passes the PDF attachment through.
2. The server unlocks it with a per-bank password from an environment secret
   (`STATEMENT_PASSWORD_<BANK>`, set on the host and in the local env, never in
   either repo) and parses it with the deterministic per-bank parser.
3. **Trust gate:** the parsed lines must chain from the opening to the closing
   balance. A statement that doesn't reconcile, or parses no lines, is not
   imported; it raises an alert instead, like an unparsed SMS.
4. Unmatched lines are ingested and recorded; matched ones only confirm.

---

## Tools reference

- `data_sync` — commit the server's pending changes and bring in remote ones now,
  merging if both moved (Workflow B steps 1 and 4). Reports the commit it ended on.
- `version` — the deployed code commit (`sha`). Use it to confirm a code
  deploy is live before syncing data that depends on it (Workflow C).
- `report` / `profile` / `*_list` / `item_get` — reads; safe anytime.
- `check` (code CLI) — render pages locally to validate data without the server.

## Quick checklist (local edit → live)

- [ ] code-coupled? `version` shows the new sha before touching data
- [ ] `data_sync` (server commits pending writes; no FAILED/deferred)
- [ ] `git fetch` → `git pull --rebase` (resolve conflicts onto server serialization)
- [ ] edit → commit → `git push` (never `--force`)
- [ ] `data_sync` (server picks up your commit)
- [ ] verify: `git log`, `git status`, `check` the touched domains

## Quick checklist (code deploy)

- [ ] `data_sync` succeeds (FAILED → stop, fix first)
- [ ] push code → `version` shows the new sha
- [ ] `data_sync` again; check transactions if their storage changed
