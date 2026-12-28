# Design

## Context

Greenfield repo. Motivation and scope are in `proposal.md`, and the behaviour is in `specs/`. Constraints come from `plans/whatsapp-business-app/001_creator-gtm/research.md`:
- Buyers pay the seller's own UPI ID, so the platform never holds money.
- Bots stay business-specific.
- Reminders go out as utility messages.
- Message rates change often.
- An unverified Cloud API number can still answer inbound `wa.me` chats.
- Onboarding many sellers to Cloud API needs Meta Tech Provider status. That is deferred, so in v1 we enter each tenant's Cloud API credentials by hand.

The user's choices are:
- A Python app.
- A multi-tenant SaaS.
- A switchable official/unofficial provider.
- n8n for every workflow and connector, with the bot's step logic in Python and n8n as its trigger.
- Backend first: the seller frontend comes in a later change.

## Goals / Non-Goals

**Goals:**
- One deployable stack (`docker compose up`) that runs the full order flow for 2-3 design-partner tenants.
- Swap the WhatsApp provider per tenant without touching business logic or n8n flows.
- The Python app is the only trust boundary. n8n stays a replaceable worker.

**Non-Goals:**
- Horizontal scaling. One app replica and one n8n is enough for tens of tenants.
- Interactive WhatsApp buttons and lists. Numbered text menus work on both providers; buttons are unreliable on the unofficial one.
- Postgres row-level security. App-level tenant scoping plus tests is enough in v1.
- Any seller UI. The generated OpenAPI docs (`/docs`) are the pilot's staff console.

## Decisions

### 1. Compose open-source services and build only the business core

```
 Buyer's WhatsApp
       │
 ┌─────▼──────────────┐   webhook (secret in URL)   ┌──────────────────────────┐   events (HMAC, outbox)   ┌──────────┐
 │ Evolution API      │ ──────────────────────────► │ Python app (FastAPI)     │ ────────────────────────► │   n8n    │
 │ Baileys | CloudAPI │ ◄────────────────────────── │ tenants, contacts,       │ ◄──────────────────────── │ bot trig.│
 └────────────────────┘   send text/template        │ catalog, orders, bot     │  service API (1 key)      │ reminders│
                                                    │ staff REST API, pay page │                           │ connectors│
                                                    └──────────┬───────────────┘                           └──────────┘
                                                               │
                                                           Postgres (app db; evolution and n8n get their own dbs)
```

- **Evolution API** is the WhatsApp gateway. Per instance it can run Baileys (`WHATSAPP-BAILEYS`) or Cloud API (`WHATSAPP-BUSINESS`) behind one REST API, so "switch provider" means recreating the tenant's instance with the other integration. *Alternatives:* WAHA Core is limited to one session on the free tier, which does not work for multi-tenant. Calling Meta directly and writing Baileys ourselves would cost two integrations and a Node sidecar. We keep one small `gateway.py` client as the only module that knows Evolution, so a direct Meta client can replace it later.
- **n8n** runs the order bot, the unpaid-reminder schedule and future connectors (Sheets, email, Instagram).
- **The Python app** owns data, rules and the bot. It uses FastAPI and SQLAlchemy 2 with Alembic, and is API-first: staff endpoints under `/api`, n8n endpoints under `/svc`, webhooks under `/webhooks`. Its one HTML page is the buyer pay page. The frontend can be any client of `/api`.

### 2. The boundary between Python and n8n

| Python app owns | n8n owns |
|---|---|
| Webhook auth, tenant resolution, dedupe (unique `(channel_id, provider_msg_id)`) | Triggering the bot on `message.received` (calls `POST /svc/bot/step`) |
| 24h-window and template rules, STOP/opt-out, sending | Reminder schedule (cron calls `GET /svc/orders/due-reminders`) |
| All tenant secrets, encrypted at rest (Fernet key from env) | Notifying sellers of handoffs (email node, the platform's own SMTP credential; Mailpit in dev) |
| Order state machine and allowed transitions | Future third-party connectors |
| Order-bot step logic and conversation state | |

n8n never talks to WhatsApp directly. It calls `/svc` endpoints, so window rules apply to everything. This also keeps us inside n8n's Sustainable Use License: n8n holds only our own service key, never tenant credentials. *Alternative considered:* bot steps in an n8n Code node. It's visual, but hard to unit-test, and its state round-trips through the API on every message.

### 3. Bot logic in Python, triggered by one shared n8n workflow

`app/bot.py` holds `step(state, message, ctx) -> (new_state, replies, actions)`. It's a pure function, unit-tested with pytest, and it doesn't touch the database or the network. `POST /svc/bot/step {tenant_id, message_id}` loads the state and runs `step`. Then it applies the actions (create order, pause, emit handoff), sends the replies and stores the result on the message row. A repeat call for the same message returns the stored result, which makes it idempotent. State older than 24h is dropped. The step holds a row lock on the contact and first handles that buyer's earlier unhandled messages, so a burst is answered in order even when n8n runs steps concurrently. All steps are recorded before any reply is sent (at-most-once replies).

The app posts every event to one n8n URL, so one router workflow (`n8n/workflows/events.json`) serves all tenants. It verifies the HMAC over the raw body, then routes: `message.received` (not paused) calls the step endpoint with retries, and `handoff.requested` emails the owner. A second workflow (`payment-reminder.json`) runs every 15 minutes. Keeping n8n in the loop means connectors (for example logging orders to a sheet) can be added after the step without touching Python. *Alternatives:* a workflow per tenant, which multiplies maintenance; or the app calling `step` directly on webhook receipt, which is faster but breaks the "n8n runs every workflow" rule. If n8n's extra hop becomes a problem, it is a one-line switch.

### 4. Outbox for events

Events are written to an `events` table in the same transaction as the change that caused them. A background thread in the app delivers pending rows (`FOR UPDATE SKIP LOCKED`) strictly in creation order. It retries any non-2xx with exponential backoff (capped at 1h), because n8n answers 404 while a workflow is unpublished, and it stops at the first event that isn't due, so later events never overtake a retrying one. n8n deduplicates on event id. *Alternative:* a direct POST, which loses events whenever n8n is down.

### 5. Data model (all tables carry `tenant_id`)

- `tenants`: name, VPA, payee name, COD allowed, reminder delay, template map (JSON: event to template name and language).
- `users`: email, password hash (argon2), role owner|staff.
- `sessions`: user, SHA-256 of the token, last-used time.
- `channels`: provider, Evolution instance name, encrypted credentials, status, webhook secret, phone.
- `contacts`: E.164 phone, name, last inbound time, opted-in time or null, bot-paused-until, bot state JSON plus updated-at.
- `messages`: direction, type, text, media URL, provider message id, category, status, bot result JSON (for step idempotency).
- `products`: code (unique per tenant, lowercased index), name, price in paise, description, image, options list, hidden.
- `orders`: per-tenant sequence number, contact, status, payment method, total in paise, address, tracking, pay token, reminded-at. `order_lines` holds snapshot name, option, quantity and unit price.
- `events`: type, payload, status, attempts, next-attempt time.

Money is stored as integer paise. Every repository function takes `tenant_id` as its first argument, and a single cross-tenant test suite covers every service endpoint.

### 6. Pay page

`GET /pay/{token}` uses a 32-byte random token. It renders a `upi://pay?pa=…&pn=…&am=…&cu=INR&tn=Order%20%23N` intent as a button and as a QR code (generated server-side with `segno`). WhatsApp does not make `upi://` links tappable, which is why the https page exists.

### 7. Auth

- `POST /api/auth/login` returns an opaque random bearer token. Only its SHA-256 is stored, its expiry slides 14 days from last use, and logout deletes it.
- Bearer tokens instead of cookies keep the API usable from `/docs`, scripts and any future frontend (web or mobile), and need no CSRF handling. *Alternative:* JWT, which can't be revoked on logout without a denylist anyway.
- Platform admin actions run through a CLI (`python -m app.admin create-tenant …`), so there is no admin UI to secure.
- The n8n service API uses a bearer key from env, compared in constant time.

## Risks / Trade-offs

- **The unofficial provider can get the number banned**, and it breaks WhatsApp's terms. → It is opt-in per tenant behind a notice. Buyer-initiated chats only: the app refuses outside-window sends on the unofficial provider. Recommend official for anyone past the pilot.
- **Evolution API 2.4+ requires licence activation** against the Evolution Foundation server, and its Apache-2.0 licence adds branding and notification conditions. → Pinned to 2.3.8 (latest stable, no activation). The required notice is in `README.md`. Check the licence terms before upgrading. `gateway.py` keeps it swappable.
- **n8n licence:** using tenant-owned credentials inside n8n would need a commercial licence. → Decision 2 keeps them out. Per-tenant connectors (for example a seller's own Google Sheet) need a licence check before they are built.
- **n8n is an extra hop on every buyer message.** If n8n is down, replies stall until it comes back; events are kept in the outbox, so nothing is lost. → Acceptable for the pilot. The switch to calling `step` directly from the webhook is one line.
- **No seller UI in this change.** → Staff use `/docs` during the pilot, with us on hand. `add-seller-dashboard` is next once the API settles.
- **Cloud API onboarding is manual** (we paste a token per tenant). → Fine for 2-3 partners. Embedded Signup comes in `add-signup-and-billing`.
- **Public HTTPS is needed** for Meta webhooks (to Evolution) and the pay page. → Use a tunnel (cloudflared) in dev and Caddy on the VPS.
- **One app replica runs the outbox loop.** `SKIP LOCKED` already makes more replicas safe.

## Migration Plan

Greenfield. Deploy to one VPS with `docker compose` and Caddy. Migrations run on app start (`alembic upgrade head`). Rollback means redeploying the previous image. The migrations in this change are additive only.

## Open Questions

- Which VPS/region to host on (India region for latency). This does not change the design.
- Whether each design partner starts on the official or the unofficial provider. Both are supported.
