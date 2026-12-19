# db.example

A complete, bootable placeholder dataset. It contains **no real data** — every
name, price, and reference is a generic sample so a fresh fork can start the app
and see all pages render.

## Boot with it

```bash
DB_ROOT=$(pwd)/db.example dash server up
# or copy it and edit in place:
cp -r db.example db && dash server up
```

To run it the way a server does, put it in a private data repo as `db/` (images go under
`storage/`) and set `DATA_REPO` and `DATA_TOKEN`; the app then downloads the repo on boot and
commits changes back through the GitHub API. Without `DATA_REPO` it just uses the local folder.

## Layout

- `items/` — the shared item store. `kind: edible` (meals, snacks, supplements,
  care, hygiene) feed health/shopping/expenses; `kind: clothing` feeds styling;
  `kind: durable` is gear.
- `health/` — `weekly_plan` (meal slots → edible item keys), `batches` +
  `routine` (dosing/care), `nutrient_targets` (→ `nutrients/`), plus
  `profile`, `gym`, `monitoring`, `clinics`, `skin_clinic`.
- `nutrients/`, `edible_categories/`, `clothing_sections/`,
  `expense_categories/` — reference vocabularies.
- `expenses/recurring.yaml`, `income/models.yaml` — expense/income config. Each entry is a budget sub-category: a unique `key`, a `name`, `cost_aed`, a `frequency` (daily | workday | weekly | biweekly | monthly | bimonthly | semiannual | yearly), optional `times` per frequency window, optional `match` text or `hours` window ([start, end) local hours) that assigns transactions to it automatically, `absorbs`, a list of category keys whose spending no other sub-category covers (typically on the Misc. line), `bill: true` when it's a payment due once per cycle (shown as paid or due) rather than an allowance, optional `first_due`, the date (YYYY-MM-DD) a bill is first due, which fixes its due dates to every cycle from then on instead of counting from the last payment, and `category`, a `transactions/categories` key; an entry without `category` budgets Misc. (spending in categories with no budget).
- `plan/` — Life · Work · Growth. `epics/` (one file per epic: `area` life/work/growth, `name`, `status` active/backlog, `order`, `tasks` and `subs` (sub-epics with their own `tasks`); an epic, sub-epic or task may name an `agent` (the Claude session that takes care of it; tasks inherit it), a task has an `id`, `title` (at most 42 characters, one line on a card), optional `estimate` hours, `notes`, `next: true` to put it in the Next section, and `archived: true` for work finished before the plan existed, which counts as done without sessions), `sessions/` (one file per month, `key: YYYY-MM`, with `sessions`: `id`, `task` ref like `epic/task` or `epic/sub/task`, `date`, `slot` like `20-21`, `lane` focus/side, `tolerates` (claim names the session may sit in, e.g. `[commute]`), `done`), `rhythm/rhythm.yaml` (`routines`: `key`, `area`, `title`, `days`, `slot`, `tolerates`, `moves` (one occurrence shifted: its `date` and `by` like `+24h` or `-2h`), `agent`, `done` and `skipped` dates; and `milestones`), `schedule/schedule.yaml` (`offscreen`: claim names the Days view leaves out, e.g. `[sleep]`; `claims`: each a `name` and a `week` of slots by weekday or range like `mon-fri`, and optional `dates` like `2027-02-08..2027-03-08` during which it replaces the undated claim of the same name (Ramadan hours, a project crunch); a name matches an area or an epic key, or is its own thing like `commute` or `sleep`; and `days`: a date or range `2026-12-28..2026-12-31` that takes another weekday's layout via `like`, for leave and holidays). A session or routine fits time nobody claims, or time claimed by its area, its epic or a name it tolerates; anything else, an overlap or a missing time gets a warning on the Days grid and in the plan tools, never a refusal) and `quarters/` (one file per quarter: `objectives` with `key_results`, each a `name`, an optional `deadline` and an explicit list of `tasks` (task refs from any epic or area; a task belongs to at most one key result)). Only sessions and routine days are ticked: a task is done when all its sessions are, a key result when all its tasks are, and an objective's progress is its done tasks over all its key results' tasks.
- `checklists/` — tap-through checklists (backpack, morning…): `name`, `icon`, `order`, and `sections` of `items` (`name`, `icon`). Checks live only in the open page and clear on reload.
- `styling/profile.yaml` — fit/size profile driving the styling review.
- `transactions/` — message parsing rules: `patterns.yaml` (regex per message
  template, `action: record | alert | ignore`), `cards.yaml` (last4/name →
  account display), `categories/` (one file per category with its rules: an exact vendor name or a transaction type such as `cash_withdrawal`, optional
  time `slot`, default `note`, and `type` override), `time.yaml` (timezone, when the day starts, the day of the month a budget period starts and the incoming vendor, such as Salary, that marks a period start when it lands within `period_marker_window_days` of it, weekend days and
  the time slots rules can target), `owner.yaml` (your own names and the wording of movements between your own accounts, such as card bill payments, so they count as self-transfers), `matching.yaml` (how close two messages must be to count as the same movement, the refund, self-transfer and statement windows, and which generic descriptions statements may replace), `counterparties.yaml` (names for counterparty account numbers found in statements), `statements/lines.jsonl` (transfer lines from `dash transactions statement-lines`), `fx.yaml` (pegged rates), `types.yaml` (transaction types and which count as
  spending). Categories, notes and refunds are derived live from these rules; a transaction stores only its
  manual `category_override` and `note`.
- `messaging/config.yaml` — Telegram `channels` and the senders the Mac relay forwards (`relay.senders`).

## Cross-references to keep valid when you edit

- Every `weekly_plan` meal-slot key and every `batches` `pool_key` must be an
  edible item key in `items/`.
- `nutrient_targets[].nutrient_key` must exist in `nutrients/nutrients.yaml`.
- Each edible item's `metadata.edible.category` must be an
  `edible_categories` key.
- `skin_clinic[].clinic_groups[].key` must be a key in `health/clinics.yaml`.
- `expense_categories[].category` must be a `transactions/categories` key.
- A session `task` and a key result `ref` must name an existing epic, sub-epic or task in `plan/epics/`.
