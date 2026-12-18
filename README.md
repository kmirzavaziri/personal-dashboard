# Personal Dashboard

A self-hostable personal dashboard — health & nutrition plan, shopping list, styling,
budget, and a day-by-day plan of life, work and growth — served as a small Flask app backed by plain YAML
files. No database: your data is **files in git**, which makes it versioned, portable, and
impossible to lose to a dead server.

## Design in one line
> **Your data is the crown jewel; the server is disposable.** The app runs from this public
> code repo; your data lives in a separate **private** repo. The server downloads it through the
> GitHub API on boot and commits changes back the same way (debounced, merged if you pushed
> meanwhile). No `git`, no clone, no disk to keep. Lose the host → redeploy, never lose data.

## Features
- **Plan**: Life · Work · Growth epics with tasks, sessions placed on days (Focus / Side) and routines, a quarter of
  objectives and key results that link into any epic or task, plus Backlog and Done. Only sessions are ticked; the rest is worked out.
  A schedule in the data lets areas, epics and names like commute or sleep claim hours; sessions in someone else's time,
  overlaps and untimed sessions get a warning on the card and in the plan tools.
- **Health plan** (weekly meals, nutrient targets, routines, gym, skincare), **Shopping list**
  (with live store price/stock), **Styling** pipeline, **Budget**.
- Glass UI, mobile-friendly, collapsible sections, PWA installable.
- **Two ways to edit:** quick toggles in the web UI, and conversational edits from the Claude
  app via a built-in **MCP** endpoint — no computer needed.

---

## How it's wired

One Render service serves the app on **two hostnames**, gated differently:

| Hostname | Serves | Gate |
|----------|--------|------|
| `dash.<domain>` (web UI) | full UI + everything | **Cloudflare Access** (your email) |
| `api.<domain>` (API)     | `/mcp` + `/api/*` | **default-deny bearer token** (whole host) |

Every request passes two app-level gates, in order:

1. **Origin lock (`CF_PROXY_SECRET`):** reject anything that didn't arrive through your
   Cloudflare proxy (which injects a secret header). This closes the raw `*.onrender.com`
   backdoor and — critically — makes **`Host`-header spoofing impossible**: the app can't
   distinguish a forged `Host: dash.<domain>` from a real one on its own, so it trusts the
   CF-only header instead. Only `/healthz` is exempt (Render's health probe; it returns just
   `"ok"`).
2. **Authorization:**
   - **UI hosts** (those in `WEB_HOSTS`) → allowed; Cloudflare Access already gated the whole
     host at the edge with interactive SSO.
   - **Every other host** (the API subdomain, the raw Render URL, anything spoofed) →
     **default-deny**: the request must carry a valid `Authorization: Bearer <API_TOKEN>`,
     or be a GitHub webhook with a valid HMAC signature. Otherwise `401`. Nothing is
     allow-listed per-path, so no endpoint can be accidentally left open.

`WEB_HOSTS` is **fail-closed**: leave it unset and the UI serves nowhere but localhost. So a
misconfigured deploy hides the UI rather than exposing it.

### Why spoofing can't get in
- Skip Cloudflare and hit the origin directly → no secret header → `403`.
- Point your own domain/proxy at the origin → you don't know the 256-bit secret → `403`.
- Forge `Host: dash.<domain>` at the origin → origin lock fires *before* the host check → `403`.
- Enter via the api edge with a forged `Host` → Cloudflare forwards the edge hostname it
  served, not your header → treated as the api host → `401`.
- Forge `X-Forwarded-Host` → ignored; the app reads the real `Host` (no `ProxyFix`).

**Two invariants this rests on — don't break them:**
1. **Keep `CF_PROXY_SECRET` set in production.** It is what defeats Host-spoofing; unsetting it
   (the escape hatch) reopens that door, so use it only in an emergency.
2. **Serve both hosts over Full (strict), never Flexible.** On a Flexible zone the CF→origin
   hop is plaintext HTTP and the bearer token would leak there — the per-host Configuration
   Rule in step 5 fixes this.

---

## Self-host your own tenant

You need: a GitHub account, a free **Render** account, and a domain on **Cloudflare**.

### 1. Fork this repo
Public — code only, no data.

### 2. Create a private `dashboard-data` repo
Two folders at its root:
```
db/        # your YAML data (start from db.example/ in this repo)
storage/   # images, etc.
```
Seed it from the sample: copy this repo's `db.example/` to `db/` in the data repo, commit, push.

### 3. Create a token for the data repo
The app reads and commits the data repo through the GitHub API. Create a **fine-grained personal
access token** (*GitHub → Settings → Developer settings → Fine-grained tokens*):
- **Repository access:** only `<you>/dashboard-data`.
- **Permissions:** *Contents* → **Read and write** (Metadata read-only is added automatically).

Commits are attributed to the token's owner. Expiring tokens need renewing on the host.

How sync works: on boot the server downloads the repo (one tarball) into `DATA_DIR`, a throwaway
working copy. Writes are committed through the API 10 s after the last change, at most 30 s
after the first, and once more on shutdown (SIGTERM). If the branch moved meanwhile (you pushed
from your laptop), the server makes a merge commit: files changed on one side take that side,
`*.jsonl` changed on both sides keep the lines of both, and any other file changed on both sides
keeps **your pushed version** (the server's version stays in history as the merge's second
parent). On a GitHub rate limit it waits for the reset and keeps the changes pending.

### 4. Deploy on Render
*New → Blueprint* → pick your fork (it reads `render.yaml`). Set these env vars when prompted:

| Var | Value |
|-----|-------|
| `DATA_REPO` | `<you>/dashboard-data` (owner/name) |
| `DATA_TOKEN` | the fine-grained token from step 3 |
| `DATA_BRANCH` | optional, default `main` |
| `WEB_HOSTS` | `dash.<your-domain>` — comma-separated; **the UI serves only on these** |
| `ALLOWED_EMAIL` | your email (informational; Cloudflare Access enforces the real gate) |
| `API_TOKEN` | a random secret the API host requires — MCP, message ingest, etc. (`openssl rand -hex 32`) |
| `WEBHOOK_SECRET` | a random secret to enable GitHub-webhook syncs (`/api/webhook`) |
| `CF_PROXY_SECRET` | a random secret for the origin lock — **set last**, see step 6 (`openssl rand -hex 32`) |
| `ENABLE_MAC` | `false` unless you set up the Mac bridge |

`render.yaml` builds the Dockerfile and health-checks `/healthz`. Verify a deploy landed by
hitting **`https://<your-render-url>/version`** — it returns the deployed commit SHA.

### 5. Cloudflare — DNS, TLS, Access
In your `<domain>` zone:

1. **DNS** — two proxied (🟠) CNAMEs → your Render URL:
   - `dash.<domain>` → `<your-service>.onrender.com`
   - `api.<domain>`  → `<your-service>.onrender.com`
   Add both as **Custom Domains** on the Render service too.
2. **TLS** — Render serves valid HTTPS, so use **Full (strict)**. If your zone default is
   *Flexible* (to not disturb other subdomains), add a per-host override instead:
   *Rules → Configuration Rules*, expression
   `(http.host in {"dash.<domain>" "api.<domain>"})`, set **SSL → Full (strict)**.
3. **Access** (*Zero Trust → Access → Applications → Add → Self-hosted*):
   - Application domain: **`dash.<domain>` only** (do **not** add the api host — it uses a
     token, not interactive login).
   - Policy: **Allow**, Include → Emails → your email.

### 6. Close the origin backdoor (origin lock)
Without this, anyone hitting the raw `*.onrender.com` URL bypasses Access.

1. *Rules → Transform Rules → Modify Request Header → Create*:
   - Expression: `(http.host in {"dash.<domain>" "api.<domain>"})`
   - **Set static** header `X-Proxy-Secret` = your `CF_PROXY_SECRET` value.
   - Deploy.
2. **Only then** set `CF_PROXY_SECRET` in Render (step 4). Order matters — if the header rule
   isn't live first, Cloudflare's own requests get `403`'d too.

**Verify:** `https://<render-url>/` → `403`, `https://dash.<domain>/` → Access login,
`https://api.<domain>/` → `401`, `https://api.<domain>/mcp` (no token) → `401`.
**Escape hatch:** delete `CF_PROXY_SECRET` in Render to disable the lock (emergency only — it
reopens Host-spoofing; see *Why spoofing can't get in*).

### 7. Connect MCP + webhook (optional)
- **MCP** — add `https://api.<domain>/mcp` as a remote connector in the Claude app, with the
  `API_TOKEN` as its bearer token.
- **GitHub webhook** — in the data repo: *Settings → Webhooks*, payload URL
  `https://api.<domain>/api/webhook`, content-type `application/json`, secret = `WEBHOOK_SECRET`.
  Lets out-of-band edits (a hand-push to the data repo) trigger an immediate sync.

Done — edits in the app commit back to your private repo automatically; git is your backup.

### 8. Bank SMS → transactions (optional)
Bank texts become transactions in the budget. Raw messages land in `db/messaging/inbox/YYYY-MM.jsonl`
(the same message arriving twice within two days is stored once); rules in
`db/transactions/patterns.yaml` turn each into a transaction, a Telegram alert (declines, bills) or
nothing. Alerts fire only for messages sent within the last day, so history never pings you. Two
complementary paths feed it; use either or both.

**iPhone Shortcut — real time, best effort.** iOS won't let an app read SMS, so a built-in
automation forwards each message as it arrives (Shortcuts → *Automation → + → Message*):
1. Filter **Message contains** a single space `" "` as a catch-all.
2. Action **Get Contents of URL**: `https://api.<domain>/api/ingest/sms`, method **POST**, header
   `Authorization: Bearer <API_TOKEN>`, request body **JSON** with field `text` = *Shortcut Input*.
3. **Run Immediately**.

If the phone is offline when a text arrives, that POST fails and the message is never retried.

**Mac relay — complete, catches up.** With *Messages in iCloud* on (and *Text Message Forwarding*
to the Mac), a Mac holds every SMS the phone received, even ones that arrived while the phone was
offline. The relay reads `~/Library/Messages/chat.db` and forwards texts from the senders listed in
`db/messaging/config.yaml` (`relay.senders`), so personal chats never leave the Mac:
```bash
# DASHBOARD_API_URL=https://api.<domain>/mcp and DASHBOARD_API_TOKEN=<API_TOKEN>, as env vars or in ~/.config/dashboard/env
dash messaging relay preview --since 2026-01-01   # counts per sender and month; sends nothing
dash messaging relay start --since 2026-01-01     # background job: at login, on new messages, hourly; retries failures
dash messaging relay status                       # running?, progress, last result
dash messaging relay stop
```
`start` works from Terminal on the Mac or over SSH.
The relay is opt-in: nothing reads Messages until you run `start`, and only senders listed in
`relay.senders` are forwarded. macOS guards `chat.db`, so the background job needs Full Disk Access
once, granted at the Mac itself. `start` puts a private copy of Python at
`.venv/bin/dashboard-relay-python`, used by nothing but the relay, so the grant covers only it, not
every Python script on the Mac. In *System Settings → Privacy & Security → Full Disk Access* click
**+**, press **Cmd+Shift+G**, paste that path (`status` prints it after a failed run), **Open**, and
switch it on; the relay retries every minute. After a Homebrew Python upgrade, run `start` again and
re-allow the new copy.

**Starting from an iPhone backup.** No Mac history yet? Make an unencrypted local backup in Finder
(select the iPhone → *Back up all of the data … to this Mac*, *Encrypt local backup* off) and
import its texts; re-running is safe:
```bash
dash messaging relay import-backup --since 2025-01-01
```

---

## Local development
```bash
make install          # venv + deps + `dash` alias
dash server up        # run locally (data from ./db, ./storage; UI open on localhost/LAN)
dash check            # smoke-test all pages render
dash --help           # CLI: reports, store scraping, health, styling, mac
```
Locally, `WEB_HOSTS` is unset so the UI is served on localhost/LAN automatically; no auth.
`DB_ROOT` / `STORAGE_ROOT` override the data location (default `./db`, `./storage`). Without
`DATA_REPO` the app reads and writes those folders directly and syncs nothing.

## Endpoints
| Path | Purpose | Reachable |
|------|---------|-----------|
| `/` and feature pages | web UI | UI hosts only, behind Access |
| `/mcp` | MCP JSON-RPC | bearer `API_TOKEN` |
| `/api/ingest/<source>` | store a message (or a JSON list of them) in the inbox and parse it into transactions | bearer `API_TOKEN` |
| `/api/webhook` | GitHub webhook → sync data | HMAC `WEBHOOK_SECRET` |
| `/api/sync` | manual "sync data now" (commit pending, bring in remote) | UI host (via Access) or bearer token |
| `/version` | deployed commit SHA | UI host (via Access) or bearer token |
| `/healthz` | liveness — returns `"ok"` | always public (Render health check) |

Confirm a deploy: open `/version` in the browser on the UI host, or
`curl -H "Authorization: Bearer <API_TOKEN>" https://api.<domain>/version`.

## Structural migrations
Data and code migrate together in a short window (no zero-downtime needed):
1. Pause the deployed app. 2. Clone `dashboard-data`, change code + write a migration script,
run it on the clone. 3. Push data + code. 4. Redeploy → new code + new data shape, consistent.

## Optional — My Mac bridge
Drive your Mac's terminal from your phone via the server over Tailscale: `ENABLE_MAC=true` +
`MAC_HOST` (its tailnet name) + a Tailscale auth key for the container. See `DEPLOY_PLAN.md`
in your data repo.

## License
MIT.
