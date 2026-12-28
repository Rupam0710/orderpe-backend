# OrderPe (backend)

A multi-tenant backend that turns Instagram/WhatsApp chats into logged orders paid to the seller's own UPI ID. It is API-first; the seller UI comes later (`add-seller-dashboard`).

- Spec and plan: `openspec/changes/add-order-bot-foundation/`
- Roadmap: `plans/whatsapp-business-app/002_product-build/roadmap.md`

## Run locally

```bash
cp .env.example .env            # then replace every change-me (see the comments in the file)
docker compose up -d --build
```

| Service | Host URL | Notes |
|---|---|---|
| App API + docs | http://localhost:8100/docs | Staff console for the pilot |
| Evolution API | http://localhost:8180/manager | WhatsApp gateway |
| n8n | http://localhost:5690 | Workflows |
| Postgres | localhost:5433 | Databases: app, evolution, n8n, app_test |

First run only: import and publish the n8n workflows and the dev SMTP credential with `./scripts/n8n_import.sh`. Re-run it after editing anything in `n8n/`.

| Also running | URL |
|---|---|
| Mailpit (dev mail catcher for handoff emails) | http://localhost:8025 |

Create a seller (platform admin):

```bash
docker compose exec -e ADMIN_OWNER_PASSWORD='<10+ chars>' app python -m app.admin create-tenant --name "Asha Kurtis" --vpa asha@okicici --owner-email asha@example.com
```

The seller then logs in at `/docs`: call `POST /api/auth/login`, click **Authorize**, paste the token, and use the `/api/*` endpoints.

### Checks

- Unit and API tests (need Postgres from compose): `uv sync && uv run pytest`
- End-to-end through the real n8n: `uv run python scripts/smoke_order.py`. This plays an order chat and a HELP handoff through webhook → app → n8n → bot. There is no real phone, so WhatsApp sends show as failed; that is expected.

## How a message flows

```mermaid
sequenceDiagram
    autonumber
    actor Buyer
    participant Evo as Evolution API (WhatsApp)
    participant App as OrderPe app
    participant DB as Postgres
    participant N8N as n8n

    Buyer->>Evo: WhatsApp message
    Evo->>App: POST /webhooks/evolution/{channel}/{secret}
    App->>DB: store message once, add message.received to the events outbox
    App->>N8N: signed POST /webhook/events (background delivery loop)
    N8N->>N8N: check the signature
    N8N->>App: POST /svc/tenants/{t}/bot/step
    App->>App: app/bot.py decides the reply, creates the order if confirmed
    App->>Evo: send reply
    Evo->>Buyer: WhatsApp reply
```

Payment reminders run on a timer:

```mermaid
sequenceDiagram
    participant N8N as n8n (cron, every 15 min)
    participant App as OrderPe app
    N8N->>App: GET /svc/payment-reminders/due
    App-->>N8N: orders still awaiting payment
    loop each due order
        N8N->>App: POST /svc/tenants/{t}/orders/{id}/remind
        Note over App: at most once per order
    end
```

### What the bot asks

`app/bot.py` handles one message at a time. The buyer sends a product code, then the bot walks through these questions:

```mermaid
flowchart LR
    code([Buyer sends product code]) --> opt{Product has options?}
    opt -- yes --> option[Pick size or option]
    opt -- no --> qty
    option --> qty[Quantity 1-20]
    qty --> name[Name]
    name --> address[Address or location pin]
    address --> cod{COD allowed?}
    cod -- yes --> payment[UPI or COD]
    cod -- no --> confirm
    payment --> confirm{Reply 1 to confirm}
    confirm -- 1 --> order([Order created])
    confirm -- 2 --> cancel([Cancelled])

    help[/HELP, daily cap hit, or 3 unclear replies in a row/] --> handoff([Handoff: bot pauses and the owner is emailed])
```

### Order statuses

Who may make each move is enforced in `app/orders.py`. The buyer gets a WhatsApp message on paid, shipped, delivered and cancelled.

```mermaid
stateDiagram-v2
    [*] --> awaiting_payment: UPI order
    [*] --> confirmed: COD order
    awaiting_payment --> payment_claimed: buyer replies PAID
    awaiting_payment --> paid: staff
    awaiting_payment --> cancelled: staff
    payment_claimed --> paid: staff
    payment_claimed --> awaiting_payment: staff (money not received)
    payment_claimed --> cancelled: staff
    paid --> shipped: staff
    confirmed --> shipped: staff
    paid --> cancelled: staff
    confirmed --> cancelled: staff
    shipped --> delivered: staff
    delivered --> [*]
    cancelled --> [*]
```

### Event delivery and failed events

The app sends events to n8n one at a time, in order. When n8n doesn't accept an event, the app retries it with a growing delay and holds back the events after it. After 10 failed attempts (about 85 minutes), it marks the event `failed` and the events behind it go out. The app logs each event it gives up on at error level.

```mermaid
stateDiagram-v2
    [*] --> pending: event written with the change
    pending --> delivered: n8n answers 2xx
    pending --> pending: any other answer, retry later (5s, 10s, 20s... up to 1h)
    pending --> failed: 10 failed attempts (about 85 min)
    failed --> pending: you reset it by hand
    delivered --> [*]
```

Check the queue, for example before a demo. Nothing should be `pending` for long:

```bash
docker compose exec -T postgres psql -U app app -c "select status, count(*), max(attempts) from events group by 1"
```

Pending events that keep growing usually mean an n8n workflow isn't published: run `./scripts/n8n_import.sh`. Once n8n is fixed, re-send failed events:

```bash
docker compose exec -T postgres psql -U app app -c "update events set status='pending', attempts=0, next_attempt_at=now() where status='failed'"
```

Re-sent buyer messages (`message.received`) get bot replies hours late. Re-send only recent ones, or reply to those buyers yourself.

## Pilot checklist (task 7.2, needs a real phone)

Run once per provider and note the result here.

1. Expose the app and Evolution over https (for example `cloudflared tunnel --url http://localhost:8100` and the same for 8180). Set `APP_PUBLIC_URL` and `EVOLUTION_PUBLIC_URL` to the tunnel URLs, then run `docker compose up -d`.
2. Create a tenant, log in, add product K12 (`POST /api/products`).
3. **Unofficial:** `POST /api/channel/connect {"provider":"unofficial","accept_ban_risk":true}`, then scan the returned QR (a data URL; open it in a browser) from WhatsApp → Linked devices.
   **Official:** Evolution 2.3.8 stores the Meta token in a 255-char column, but long-lived tokens are longer (connect fails with Prisma `P2000`). Once per fresh database: `docker compose exec postgres psql -U app evolution -c 'ALTER TABLE evolution_api."Instance" ALTER COLUMN token TYPE varchar(1024);'`, then `docker compose restart evolution`.
   If buyer messages never arrive, Meta may have subscribed only its own test app to the WABA: check `GET graph.facebook.com/v25.0/<waba_id>/subscribed_apps` lists your app, else `POST` the same URL with the access token.
   In the Meta app, set the WhatsApp webhook to `<EVOLUTION_PUBLIC_URL>/webhook/meta` with verify token = `META_VERIFY_TOKEN` from `.env`. Then `POST /api/channel/connect {"provider":"official","phone_number_id":…,"access_token":…,"waba_id":…}`. To notify buyers outside the 24h window, map approved templates in `PATCH /api/tenant/settings` → `template_map`.
4. From another phone, open the product's `order_link`. Go through size → qty → name → address → confirm, open the pay link, then reply PAID.
5. Staff: `POST /api/orders/{id}/status` → paid → shipped (with tracking) → delivered. The buyer should get a message at each step.

| Provider | Date | Result |
|---|---|---|
| Unofficial | 2026-12-24 | Passed: QR link, order chat, pay link, PAID, and paid → shipped → delivered all reached the buyer; delivered/read ticks update. The QR rotates every ~20s, so show a self-refreshing image rather than a saved one. |
| Official | 2026-12-24 | Passed on Meta's test number: order chat, pay link, PAID, and paid → shipped → delivered all reached the phone. Known gap: Evolution 2.3.8 crashes on Meta delivered/read callbacks (`reading 'name'`), so outbound messages stay `sent`. |

## Pinned versions

| Component | Version | Why pinned |
|---|---|---|
| Evolution API | `v2.3.8` | Latest stable. **2.4.0+ requires licence activation** (see below) and is still a release candidate (rc3, Dec 2026) |
| n8n | `3.7.5` | Latest release at time of writing |
| Postgres | `17-alpine` | |

### Before upgrading Evolution API to 2.4+

From 2.4.0, every Evolution instance must be activated against the Evolution Foundation licensing server. Until it is activated, all business endpoints return `503 LICENSE_REQUIRED`. The routes `/license/*`, `/manager/**`, `/health` and `/server/ok` stay public. There are three ways to activate:
- Set an existing licensing key as `AUTHENTICATION_API_KEY`.
- Register through `/manager/login`.
- Use headless auto-activation with the `EVOLUTION_OPERATOR_EMAIL` env var (added in 2.4.0-rc2).

Also run its new migration (`RuntimeConfig` table). Before upgrading, check the cost and terms at https://docs.evolutionfoundation.com.br/licensing.

## Third-party notices

**This system uses [Evolution API](https://github.com/evolution-foundation/evolution-api)** as its WhatsApp gateway. Evolution API is Apache-2.0 licensed with additional conditions. Its LICENSE requires projects that use it to show a notice like this one to system administrators, and not to remove the logo or copyright in its manager UI. We use the manager unmodified.

n8n is used under the Sustainable Use License. n8n holds only this platform's own service key, never a tenant's credentials.
