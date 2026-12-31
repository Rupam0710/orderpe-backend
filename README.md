# OrderPe (backend)

A multi-tenant backend that turns Instagram/WhatsApp chats into logged orders paid to the seller's own UPI ID. It is API-first. The seller and buyer UI lives in its own repo, [orderpe-frontend](https://github.com/Rupam0710/orderpe-frontend) (a responsive web app / PWA, built from `docs/frontend-handoff.md`).

- Spec and plan: `openspec/changes/add-order-bot-foundation/`
- Buyer sign-in and orders: `openspec/specs/buyer-access/` (archived change `openspec/changes/archive/2026-12-30-add-buyer-auth/`); the frontend contract is `docs/frontend-handoff.md`
- Product image upload, staff and admin password reset, chat-list pause reason and last message: `openspec/specs/chat-list/`, `product-images/`, `seller-passwords/` (archived change `openspec/changes/archive/2026-12-30-add-seller-tools/`)
- Frontend: [orderpe-frontend](https://github.com/Rupam0710/orderpe-frontend) (private) keeps a copy of the handoff as `docs/backend-handoff.md`; re-copy it after API changes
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

**Database roles.** `POSTGRES_PASSWORD` belongs to the superuser `app`, which only admin commands use. The app connects as `orderpe` (password `APP_DB_PASSWORD`), which owns the `app` database and nothing else. Evolution and n8n have their own roles. Tests use `orderpe_test`, which owns only `app_test`.

**Upgrading an existing stack** (volume created before these roles existed): add `APP_DB_PASSWORD`, `EVOLUTION_DB_PASSWORD` and `N8N_DB_PASSWORD` to `.env` (32+ random characters each, for example `openssl rand -hex 24`), then run once:

```bash
docker compose up -d postgres
docker compose exec -T postgres sh -s < deploy/postgres-roles.sh   # idempotent; creates the roles and hands each database's tables to its role
docker compose up -d --build
```

A fresh volume runs that script automatically.

First run only: import and publish the n8n workflows and the dev SMTP credential with `./scripts/n8n_import.sh`. Re-run it after editing anything in `n8n/`.

| Also running | URL |
|---|---|
| Mailpit (dev mail catcher for handoff emails) | http://localhost:8025 |

Create a seller (platform admin):

```bash
docker compose exec -e ADMIN_OWNER_PASSWORD='<10+ chars>' app python -m app.admin create-tenant --name "Asha Kurtis" --vpa asha@okicici --owner-email asha@example.com
```

A seller forgot their password: the owner resets a staff member's from the Staff screen (`PUT /api/tenant/staff/{id}/password`); for an owner, the platform admin runs the command below. Both sign the user out everywhere; nothing is emailed.

```bash
docker compose exec -e ADMIN_OWNER_PASSWORD='<new, 10+ chars>' app python -m app.admin reset-password --email asha@example.com
```

Product images uploaded with `PUT /api/products/{id}/image` (JPEG, PNG, WebP or AVIF, up to 1 MB) are kept in the `media` volume and served at `/media/...`. A product can also carry up to 5 extra photos: `POST /api/products/{id}/images` adds one (same body rules) and `DELETE /api/products/{id}/images/{name}` removes one; product JSON lists them all in `images`, main photo first.

Demo data instead (two sellers, orders in every status, chats): `docker compose exec app python scripts/seed_demo.py [--reset]`. Logins are printed at the end (password `orderpe-demo-1`, or `DEMO_PASSWORD`). For demos without a phone, set `GATEWAY_FAKE=1` in `.env` and run `docker compose up -d app`: WhatsApp is simulated, connects on the first status refresh and sends nothing. Never use it in production. For the buyer screens, set `BUYER_DEMO_OTP=000000` in `.env` the same way: the demo buyer `+919811110001` signs in with that code and nothing is sent (production refuses to start with it). Never connect a real WhatsApp number to a demo seller: the seeded buyer numbers look real, and payment reminders would go to them.

The seller then logs in at `/docs`: call `POST /api/auth/login`, click **Authorize**, paste the token, and use the `/api/*` endpoints.

### Checks

- Unit and API tests (need Postgres from compose, with the roles above): `uv sync && uv run pytest`. They connect as `orderpe_test` to `app_test` and drop its schema, never the `app` database.
- End-to-end through the real n8n: `DATABASE_URL=postgresql+psycopg://orderpe:<APP_DB_PASSWORD>@localhost:5433/app uv run python scripts/smoke_order.py`. This plays an order chat and a HELP handoff through webhook → app → n8n → bot. There is no real phone, so WhatsApp sends show as failed; that is expected.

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

The app sends events to n8n one at a time, in order per seller (one deliverer at a time, even with several workers). n8n answers only after the workflow has run, so a failed bot step or email is retried instead of lost. When n8n doesn't accept an event, the app retries it with a growing delay and holds back that seller's later events; other sellers' events keep flowing:
- **n8n unreachable, restarting or its workflow unpublished** (no connection, 404, 502, 503, 504): retried for up to 24 hours, so an outage doesn't drop buyer replies.
- **The workflow ran and failed** (500, for example a bad signature, a bot step error, or the SMTP server refusing a handoff email) or any other refusal: after 10 attempts (about 85 minutes) the event is marked `failed` so one bad event can't hold up every seller. While it retries, **that seller's later events wait behind it**, so a broken SMTP credential delays that seller's bot replies by up to 85 minutes per handoff. Watch for `pending` events with `attempts > 0`.

The app logs each event it gives up on at error level. Delivered events are deleted after 30 days (`EVENT_RETENTION_DAYS`); failed ones are kept for re-sending until they pass the chat retention (180 days), since they carry message text.

Privacy housekeeping runs hourly: chat messages older than 180 days are deleted (`MESSAGE_RETENTION_DAYS`, 0 = keep forever; orders are kept), and an owner can erase one buyer on request with `DELETE /api/contacts/{id}`. Erasing covers the app database only: Evolution keeps its own copy of chats, and Mailpit keeps handoff emails until you clear them. n8n stores only failed runs, and deletes them after 72 hours.

```mermaid
stateDiagram-v2
    [*] --> pending: event written with the change
    pending --> delivered: n8n answers 2xx
    pending --> pending: any other answer, retry later (5s, 10s, 20s... up to 1h)
    pending --> failed: workflow error 10 times (~85 min), or n8n down for 24 h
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

## Seller access

Owners and staff log in with email and password and work through `/api/*` (in `/docs`; the UI is in the `orderpe-frontend` repo). Every call is scoped to their own shop; settings, staff and WhatsApp connect are owner only. Full contract: `docs/frontend-handoff.md` §1–2.

```mermaid
sequenceDiagram
    autonumber
    actor Seller as Seller (owner or staff)
    participant App as OrderPe app
    participant DB as Postgres
    participant Evo as Evolution API (WhatsApp)
    actor Buyer

    Seller->>App: POST /api/auth/login (email, password)
    App-->>Seller: seller token (14 days, renewed on use)
    Seller->>App: GET /api/orders?status=payment_claimed
    App->>DB: orders of this shop only
    App-->>Seller: orders + X-Total-Count
    Seller->>App: POST /api/orders/{id}/status (paid)
    App->>DB: check the move is allowed, save it, add to order_status_history and the events outbox
    App->>Evo: payment-received notice (24 h window or template rules)
    Evo->>Buyer: WhatsApp message
    App-->>Seller: status + buyer_notified (false with a reason if it couldn't be sent)
    Seller->>App: POST /api/contacts/{id}/takeover
    Note over App: bot paused for 24 h for this buyer
    Seller->>App: POST /api/contacts/{id}/messages (reply)
    App->>Evo: send the reply
    Evo->>Buyer: WhatsApp message
    Seller->>App: POST /api/contacts/{id}/resume
    Note over App: bot answers this buyer again
```

## Buyer access

Buyers have no account. They sign in with their phone number and a 6-digit code, then see, read-only, every order placed from that number at every seller, with a status timeline. They pay through the existing pay link. Shapes and errors: `docs/frontend-handoff.md` §2.9 and §6 G4–G5.

| Endpoint | What it does |
|---|---|
| `POST /api/buyer/otp/request` `{"phone": "98111 10001"}` | Creates a code (10 digits get `+91`). Same 202 whether or not the phone has orders |
| `POST /api/buyer/otp/verify` `{"phone": …, "code": "000000"}` | Returns a buyer token (30 days, renewed on use) |
| `GET /api/buyer/orders`, `GET /api/buyer/orders/{id}` | The buyer's orders across sellers; the detail adds `timeline` |
| `POST /api/buyer/logout` | Ends the session |

```mermaid
sequenceDiagram
    autonumber
    actor Buyer as Buyer (browser)
    participant App as OrderPe app
    participant DB as Postgres

    Buyer->>App: POST /api/buyer/otp/request (phone)
    App->>DB: check per-phone limits, store the code hashed
    Note over App: demo: the code is BUYER_DEMO_OTP and nothing is sent<br/>else sent from your number (BUYER_OTP_INSTANCE) if a seller knows the phone<br/>no demo code and no sender: 503 otp_unavailable
    App-->>Buyer: 202 (same answer for any phone)
    Buyer->>App: POST /api/buyer/otp/verify (phone, code)
    App->>DB: newest code only, 5 tries, single use, then create a buyer session
    App-->>Buyer: buyer token
    Buyer->>App: GET /api/buyer/orders (Bearer buyer token)
    App->>DB: orders whose contact phone = session phone, at every seller
    App-->>Buyer: orders, newest first, with pay_token while the pay link is live
    Buyer->>App: GET /api/buyer/orders/{id}
    App->>DB: order_status_history for that order
    App-->>Buyer: order + timeline
    Buyer->>App: POST /api/pay/{pay_token}/claim ("I've paid")
    Note over App,DB: same move as replying PAID in WhatsApp: adds payment_claimed to the timeline
```

- **Real codes** are sent over WhatsApp from **your own number**, never a seller's: whoever owns the sending number can read the code, and a buyer session sees orders at every seller. **Turning on real codes:** in the Evolution manager (http://localhost:8180/manager) create an instance named for example `orderpe-otp`, with no webhook, and scan its QR with a spare WhatsApp number you own (never a seller's). Then set `BUYER_OTP_INSTANCE=orderpe-otp` in `.env` and run `docker compose up -d app`. Codes go only to phones that some seller has as a contact; any other phone gets the same 202, but no message. A failed send also answers 202 and is logged at error level, with the code masked. At most 200 codes are sent per hour across all phones; past that, every request answers 503. The code is never stored in any seller's chat. Risk: an unofficial number messaging strangers can be banned by WhatsApp. Moving to an official number with a Meta authentication template is still open (Q1).
- **Demo code:** set `BUYER_DEMO_OTP=000000` in `.env`, then `docker compose up -d app`. It sends nothing, and works only for phones that no real seller knows: if any seller whose owner email doesn't end in `.demo` has that phone as a contact, the request falls back to a real code. With neither set, sign-in answers 503 `otp_unavailable`. `APP_ENV=production` refuses to start with it set, and it must never be on any stack with real buyers: anyone could read their orders and addresses.
- **Limits, per phone:** one code per 30 s, 5 per hour; 3 wrong tries kill a code, and 10 wrong tries in 24 hours block new codes (429); each code works once and lasts 5 minutes. The demo code obeys them too. To clear them in dev: `docker compose exec -T postgres psql -U app app -c "delete from buyer_otps"`.
- **Buyer and seller tokens are separate:** each gets 401 on the other's routes. In `/docs`, **Authorize** holds one token for the whole page, so with a buyer token use the **buyer** section (`/api/buyer/orders`, not the seller `/api/orders`).
- **Timeline:** read from `order_status_history`, written on every status change (the events outbox is pruned, so it can't serve as history). Orders created before this table existed show two steps: placed and current.
- **Erased buyers:** when a seller erases a buyer, that seller's orders disappear from the buyer's list; other sellers' orders stay.
- **Housekeeping:** idle buyer sessions and codes older than a day are deleted hourly with the other purges.

Try it: run the demo seed, set `BUYER_DEMO_OTP`, open `/docs`, request and verify a code for `9811110001` (the demo buyer, with orders at both sellers), click **Authorize**, paste the token, and call `GET /api/buyer/orders`.

## Pilot checklist (task 7.2, needs a real phone)

Run once per provider and note the result here.

1. Expose the app and Evolution over https (for example `cloudflared tunnel --url http://localhost:8100` and the same for 8180). Set `APP_PUBLIC_URL` and `EVOLUTION_PUBLIC_URL` to the tunnel URLs, then run `docker compose up -d`. Requests that arrive through a proxy or tunnel (any `X-Forwarded-For`, `Forwarded`, `X-Real-IP` or `CF-Connecting-IP` header) get 404 on `/svc`, `/webhooks` and `/docs`, so a tunnel at port 8100 serves only `/api`, `/pay` and `/media`; Evolution and n8n still reach those paths over the Docker network. A tunnel or port-forward that adds none of those headers would still expose them, so Caddy is the real control. For a pilot, put `deploy/Caddyfile` in front anyway (it adds HTTPS, HSTS and the same path filter) and set `APP_ENV=production`, which refuses to start with `GATEWAY_FAKE=1`, an http `APP_PUBLIC_URL`, placeholder or short secrets, or a database password under 16 characters, and turns off `/docs`. To change a database password on an existing volume, put the new value in `.env` and run `docker compose exec -T postgres psql -U app -v pw="<new>" <<< "ALTER ROLE orderpe PASSWORD :'pw'"` (or `ROLE app` for `POSTGRES_PASSWORD`), then `docker compose up -d`.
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
| Evolution API | `v2.3.8` | **Known vulnerable:** it ships Baileys 7.0.0-rc.9 (CVE-2026-48063, spoofed incoming messages; Trivy also reports 17 critical). The fix is 2.4.0 (Baileys 7.2.0, released 2026-12-29), which **requires licence activation** (see below), so upgrading is a business decision. Until then, the bot can be fooled into claiming payment for a buyer, so staff must check the bank before marking an order paid |
| n8n | `3.7.5` | 3.7.6 exists but fixes none of the 9 HIGH findings |
| Postgres | `17-alpine` | Trivy flags gosu (Go stdlib CVE-2025-68121) and busybox; gosu only runs at container start to drop privileges. Re-pull when docker-library rebuilds it (a re-pull on 2026-12-30 found no newer build) |
| Mailpit | `v1.35.1` | Dev only; v1.27 had 3 critical findings |

Every image in `docker-compose.yml` is pinned by tag and digest, so a re-pull can't swap the image silently. To upgrade, `docker pull <image>:<tag>`, then copy the new digest from `docker inspect --format '{{index .RepoDigests 0}}' <image>:<tag>`.

The app image runs `apt-get upgrade` at build time and runs as a non-root user: rebuild it (`docker compose build --pull app`) to pick up OS fixes.

### Before upgrading Evolution API to 2.4+

From 2.4.0, every Evolution instance must be activated against the Evolution Foundation licensing server. Until it is activated, all business endpoints return `503 LICENSE_REQUIRED`. The routes `/license/*`, `/manager/**`, `/health` and `/server/ok` stay public. There are three ways to activate:
- Set an existing licensing key as `AUTHENTICATION_API_KEY`.
- Register through `/manager/login`.
- Use headless auto-activation with the `EVOLUTION_OPERATOR_EMAIL` env var (added in 2.4.0-rc2).

Also run its new migration (`RuntimeConfig` table). Back up the `evolution` database first; there is no clean way back to 2.3.8. Its `connection.update` close reasons also change (440 and 408 now end the session), so update the terminal-reason list in `app/routers/webhooks.py`. Before upgrading, check the cost and terms at https://docs.evolutionfoundation.com.br/licensing.

## Third-party notices

**This system uses [Evolution API](https://github.com/evolution-foundation/evolution-api)** as its WhatsApp gateway. Evolution API is Apache-2.0 licensed with additional conditions. Its LICENSE requires projects that use it to show a notice like this one to system administrators, and not to remove the logo or copyright in its manager UI. We use the manager unmodified.

n8n is used under the Sustainable Use License. n8n holds only this platform's own service key, never a tenant's credentials.
