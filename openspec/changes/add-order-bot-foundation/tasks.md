# Tasks

Backend only. Staff use the generated API docs (`/docs`) until `add-seller-dashboard`.

## 1. Stack and skeleton

- [x] 1.1 Read Evolution API's LICENSE and 2.4+ activation flow, then pin a version in `docker-compose.yml`. Record the activation steps in `README.md`. Verify the result is a decision on the version, plus activation notes.
- [x] 1.2 Write `docker-compose.yml` with Postgres (app, evolution and n8n databases), Evolution API, n8n and the app, plus `.env.example`. Verify `docker compose config` passes and `docker compose up` brings all four up.
- [x] 1.3 Scaffold the FastAPI app (`app/`) with settings from env, SQLAlchemy, Alembic, pytest and a test database. Verify `pytest` runs and `GET /healthz` returns 200.

## 2. Tenancy

- [x] 2.1 Add the tenants and users models and migration, and the `python -m app.admin create-tenant` CLI with VPA validation. Verify with a test that creates a tenant and rejects a bad VPA.
- [x] 2.2 Add `POST /api/auth/login` and `/logout` with argon2 hashes and hashed opaque bearer tokens (14-day sliding expiry). Verify with tests for correct login, wrong password (same message for an unknown email) and logout revoking the token.
- [x] 2.3 Add endpoints for owners to add and remove staff and to change tenant settings (VPA, COD, reminder delay, template map); staff are refused. Verify with a test that staff get 403 on settings.

## 3. WhatsApp channel and contacts

- [x] 3.1 Add the channels, contacts and messages models and migration. Encrypt credentials with Fernet. Verify with a test that a stored token is not plaintext in the database.
- [x] 3.2 Write the `gateway.py` Evolution client: create instance (Baileys or Cloud API), fetch QR, status, send text, send template, delete instance. Verify with unit tests against a mocked HTTP transport, plus a manual check against the running Evolution that a Baileys instance returns a QR.
- [x] 3.3 Add channel endpoints: connect (provider, ban-risk acceptance, credentials), QR, status, disconnect. Verify with tests that unofficial without acceptance is refused, that switching keeps contacts, and that no endpoint returns the token.
- [x] 3.4 Add the `POST /webhooks/evolution/{channel_id}/{secret}` inbound handler: secret check, E.164 contact upsert, dedupe, store text/image/location, STOP handling, connection and delivery updates. Verify with tests for duplicate delivery, bad secret, STOP and the delivered→read updates.
- [x] 3.5 Add `send_message()` with the 24h window, template fallback for official and refusal for unofficial, and outbound storage with category. Verify with tests for all three window scenarios.
- [x] 3.6 Add the contacts list with search, and the conversation endpoints: thread, staff reply, take over, resume. Verify with tests that search by number fragment works and that take over sets a 24h pause.

## 4. Workflow bridge

- [x] 4.1 Add the events outbox table and `emit()` (same transaction), plus a delivery loop with HMAC signature, backoff and `SKIP LOCKED`. Verify with a test where the endpoint is down, then up, and the event is delivered once.
- [x] 4.2 Build the service API under `/svc` with bearer key and a tenant in each path: contact read and pause, channel read, products, orders create/update, messages send, orders due for reminder. Secrets are never serialised. Verify with tests for 401 without key, 404 on tenant mismatch and no token in the channel response.

## 5. Catalog

- [x] 5.1 Add the products model and migration, and CRUD endpoints with image URL, options, hide and a case-insensitive unique code. Verify with tests for duplicate-code and hidden-product exclusion.
- [x] 5.2 Return the `wa.me` order link with each product. Verify with a test of the URL format.

## 6. Orders

- [x] 6.1 Add the orders and order_lines models (paise, per-tenant sequence, snapshot, pay token), and a state machine with allowed transitions that emits order events and notifies the buyer through `send_message()`. Verify with tests for the sequence per tenant, the price snapshot, an illegal transition refused and the tracking text on ship.
- [x] 6.2 Build the pay page `/pay/{token}` with UPI intent button and QR (segno). Verify with a test of the intent parameters (pa, am, cu, tn) and a 404 on an unknown token.
- [x] 6.3 Add the orders endpoints: list with status filter and allowed next statuses, status change, CSV export. Verify with tests for the filter and the CSV columns.
- [x] 6.4 Write `app/bot.py` `step()` as a pure function: quote by code, menu, variant, quantity, name, address/location, summary, UPI/COD, PAID, HELP, 3 strikes, daily cap, 24h expiry. Verify with pytest cases for each orders-spec scenario.
- [x] 6.5 Add `POST /svc/bot/step`, which loads state, runs `step`, applies actions (create order, pause, handoff event), sends replies and stores the result for idempotency. Verify with tests for a full UPI conversation ending in order #1 awaiting_payment with a pay link sent, and a repeated call acting once.
- [x] 6.6 Build the `n8n/workflows/events.json` router workflow (the app posts every event to one n8n URL): webhook trigger → HMAC check → skip if paused → `POST /svc/bot/step`. Verify with `scripts/smoke_order.py`, which plays a conversation through the real webhook with n8n running.
- [x] 6.7 Build the `n8n/workflows/payment-reminder.json` cron, which reminds each due order once as utility and marks `reminded_at`. Verify with a test of the due-reminders endpoint, and that a second run sends nothing.
- [x] 6.8 Add the handoff branch to `events.json`, which emails the tenant owner on handoff.requested (Mailpit catches it in dev). Verify with `scripts/smoke_order.py`: send HELP and the email arrives.

## 7. Isolation and end-to-end

- [x] 7.1 Run a cross-tenant isolation test suite that hits every `/api` and `/svc` route with another tenant's ids. Verify that all answers are 404.
- [ ] 7.2 Run a full pilot on a test number, once per provider: wa.me link → order → pay page → PAID → staff marks paid → shipped → delivered, with buyer messages at each step. Verify by recording the run in `README.md` under "Pilot checklist".

## Workflow follow-up

- Run `/opsx:archive` after the pilot passes, so the specs move into `openspec/specs/`.
- Propose `add-seller-dashboard` next (frontend on this API), then `add-shared-inbox` or `add-broadcasts-crm` as pilot feedback decides.
