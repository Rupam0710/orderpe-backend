# OrderPe frontend handoff

This is the one file a frontend session needs to build the OrderPe web app (seller console + buyer screens). It describes the backend as it is, the gaps the UI depends on, and the design brief.

**Contract basis**

- Source of truth: the backend on branch `fix/security-review` as of 2026-12-30 (`main` at `050dcc4`, which includes the buyer work, plus `add-seller-tools` in PR #4 and the security-review fixes in PR #5), with request schemas taken from its OpenAPI (`app.openapi()`). Every `/api` route in that OpenAPI is documented in §2.
- **Built since the first draft** (branch `feature/demo-seed-fake-gateway`, rebuilt into the running stack): G3 seed script, G6 pay JSON, G7 fake gateway, G10 paise on orders; then batch 2: G8 dashboard, G9 `X-Total-Count`, G11 shop/channel in `/me`, G12 `after_id`, G13 order filters, G15 input limits, G18 ban-risk notice, G19 `updated_at`; then money became paise only in every JSON response (rupee strings removed); then the security-review fixes: login throttling (G16), password change (G17), contact erase, paging validation, CSV export hardening, pay-link expiry, body-size cap and security headers; then buyer sign-in (G4) and buyer orders with a status-history timeline (G5), from the OpenSpec change `add-buyer-auth` (merged as PR #3); then product image upload (G14), staff and admin password reset (G17, Q7) and the chat-list fields (G12: `paused_reason`, `last_message`, `needs_reply` filter; Q5), from the OpenSpec change `add-seller-tools` (PR #4); then the second security review (PR #5): login throttle per email and client, 3 tries per buyer code and 10 wrong a day, a generic 502 message, and the `erased` send refusal; then real buyer codes sent from the operator's own WhatsApp number (G4, `BUYER_OTP_INSTANCE`). Those sections are marked **Done**. Order, pay and fake-gateway examples were re-captured after batch 1; the `/me` and dashboard examples come from the live seeded stack.
- The OpenAPI declares **no response schemas**: every route returns a plain `dict`. Response shapes below come from the code and were captured by running the real app (FastAPI `TestClient`, `app_test` database, the test suite's fake WhatsApp gateway from `tests/conftest.py`). Values that come from the fake or from defaults are marked: the QR strings (`data:image/png;base64,QR`) are fake, and pay links show `http://localhost:8000` because that is the default `APP_PUBLIC_URL`. In compose, the host is whatever `.env` sets (default `http://localhost:8100`).
- Anything not read from code is marked **(inferred)** or **(proposed)**.

---

## 1. Auth and session

### Seller login flow

1. `POST /api/auth/login {email, password}` returns `{token, role, tenant_id}`. The email is trimmed and lowercased on the server.
2. Send the token on every `/api/*` call as `Authorization: Bearer <token>`.
3. On app start, call `GET /api/auth/me` to restore the session (`{id, email, role, tenant_id, tenant: {name}, channel: {provider, status, phone}}`). Use it for the header's shop name and the "WhatsApp disconnected" banner for both roles.
4. Logout: `POST /api/auth/logout` returns 204 and deletes the session on the server. Then clear the token on the client.

| Property | Value (from `app/security.py`) |
|---|---|
| Token type | Opaque random string (`secrets.token_urlsafe(32)`, 43 chars). **Not a JWT**: nothing to decode on the client. |
| Server storage | `sessions` table holds `sha256(token)`, `user_id` and `last_used_at`. |
| Lifetime | **14 days sliding**: every authenticated request resets `last_used_at`. A token unused for more than 14 days returns 401. |
| Revocation | Logout deletes the session. Removing a staff user deletes their sessions (FK `ON DELETE CASCADE`), so they are logged out at once. Changing the password (`POST /api/auth/password`) signs out every other session of that user. Expired sessions are deleted hourly. |
| Cookies / CSRF | None. Bearer header only, so there is no CSRF handling. |
| Login rate limit | **10 failed logins per email from one client in 15 minutes, and 100 per email from all clients**, then 429 `"Too many failed logins. Try again later."` with a `Retry-After` header (seconds) until the oldest failure ages out; a successful login clears both counts (G16, done). The client is the address in `X-Forwarded-For`. Behind `deploy/Caddyfile`, which replaces any client-sent value, one attacker can't lock the owner out from another device; without such a proxy a client can fake the header, and the 100-per-email ceiling is the real cap. In-process memory: each app worker counts separately. Login timing doesn't reveal whether an email exists (a dummy hash is burned). |

**Client storage (inferred recommendation):** keep the seller token in `localStorage` under `orderpe.seller.token` so the PWA survives reloads. Keep the buyer token under a separate key (`orderpe.buyer.token`). Never send one where the other belongs. Use a strict CSP, because `localStorage` is readable by any injected script.

### 401 handling

Every authenticated route answers 401 in two forms:

| `detail` | When |
|---|---|
| `"Not authenticated"` | No `Authorization: Bearer …` header (or a non-Bearer scheme) |
| `"Session expired or invalid"` | Unknown, logged-out or expired token |

Rule: on any 401 from `/api/*` except `/api/auth/login`, clear the token, clear the TanStack Query cache, and redirect to `/login?next=<current path>`. A 401 from `/api/auth/login` means wrong credentials (`"Wrong email or password"`): show it inline.

### Roles

There are two roles, `owner` and `staff` (`users.role`). There is one owner per tenant, created by the platform admin. The owner adds staff.

| Endpoint group | owner | staff |
|---|---|---|
| `/api/auth/*` | ✓ | ✓ |
| `/api/orders/*` (including every status change) | ✓ | ✓ |
| `/api/products/*` (including delete) | ✓ | ✓ |
| `/api/contacts/*` (chats, reply, takeover, resume) | ✓ | ✓ |
| `DELETE /api/contacts/{id}` (erase a buyer) | ✓ | ✗ (403) |
| `/api/tenant/settings`, `/api/tenant/staff*` | ✓ | **403** |
| `/api/channel*` (WhatsApp connect, QR, status) | ✓ | **403** |
| `/api/pay/{token}`, `/api/pay/{token}/claim` | public: no login, the pay token is the credential | |

A 403 body is always `{"detail": "Only the tenant owner can do this"}`. Hide the Settings, Staff and WhatsApp nav items for staff. Staff read the shop name and channel status from `GET /api/auth/me` (G11).

Tenant isolation: every lookup is scoped to the caller's tenant. Another tenant's id returns `404 {"detail": "Not found"}`, never 403.

---

## 2. API contract (`/api/*`)

`/svc/*` (n8n service API), `/webhooks/*` and `/healthz` are out of scope. `/pay/{token}` is a server-rendered HTML page (not in OpenAPI); its JSON twin is `/api/pay/{token}` (§2.8).

### 2.0 Conventions

- JSON in and out. Timestamps are ISO 8601 UTC with `Z` (`"2026-12-29T08:40:02.858620Z"`). Show them in IST (`Asia/Kolkata`).
- **Money.** Stored as integer paise everywhere. The API is mixed:
  - **Every JSON response is paise only** (`price_paise`, `total_paise`, `unit_price_paise`, `line_total_paise`, `revenue_paise`). No rupee strings are returned. Format for display with `Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'})` on `paise / 100`.
  - The one input exception: product create/update take `price` in **rupees** (decimal, rounded half-up to paise on the server), so the form never does float maths. To prefill the edit form, use `(price_paise / 100).toFixed(2)`.
  - Rupees stay only where people read them: the CSV export's `total` column, the buyer pay page HTML and WhatsApp message text.
- Pagination is `limit`/`offset`. `GET /api/orders` and `GET /api/contacts` return an `X-Total-Count` header: the row count of the same filtered query, ignoring `limit`/`offset` (G9). Server caps: `limit` ≤ 200 (larger values are clamped), default 50. `limit < 1` or `offset < 0` is a 422.
- IDs are integers. `order.number` is the per-seller human number (`#12`). `order.id` is the global id that URLs use.
- Phone numbers are E.164 with `+` (`"+919811110001"`). Show them as `+91 98111 10001`.

### 2.1 Error shapes

`detail` comes in four shapes. Normalise them into `{message, field?, reason?}` in one place (an API client wrapper).

| Shape | Example | Where | Normalise to |
|---|---|---|---|
| string | `{"detail": "Not found"}` | 401, 403, 404, most 409s, 400, 502, and a few 422s (`"Empty message"`) | `message = detail` |
| field object | `{"detail": {"field": "vpa", "message": "vpa: must look like name@bank, e.g. asha@okicici"}}` | 422 from settings, staff and channel; 409 duplicate product code | inline error on `field` |
| reason object | `{"detail": {"reason": "outside_window"}}` | 409 from `POST /api/contacts/{id}/messages` | map `reason` to copy (§3.7) |
| pydantic array | `{"detail": [{"type": "missing", "loc": ["body", "password"], "msg": "Field required", "input": {...}}]}` | 422 schema validation on any route | `field = loc[last]`, `message = msg` with a leading `"Value error, "` removed |

| Status | Meaning in this API |
|---|---|
| 400 | Business rule (only: the owner can't be removed) |
| 401 | Not logged in or session expired (§1) |
| 403 | Owner-only endpoint called by staff |
| 404 | Not found, or belongs to another tenant |
| 409 | Conflict: illegal order move (including one that lost a race with another click), duplicate code or email, channel already connected, send refused |
| 413 | Request body over 1 MB: `{"detail": "Request body too large"}` |
| 422 | Validation (including `limit < 1` or `offset < 0`) |
| 429 | Login throttled (§1); honour `Retry-After` |
| 502 | WhatsApp gateway (Evolution) error: always `"WhatsApp gateway error. Try again."` (the cause is only in the server log) |

### 2.2 Auth: `/api/auth`

| Method | Path | Body | 200/2xx | Errors |
|---|---|---|---|---|
| POST | `/api/auth/login` | `email: string (≤254)`, `password: string (≤200)` | `{token, role, tenant_id}` | 401 `"Wrong email or password"`; 429 throttled (§1); 422 missing or overlong field |
| POST | `/api/auth/password` | `current_password: string`, `new_password: string (≥10, ≤200)` | 204; this token stays valid, the user's other sessions are revoked | 403 `"Current password is wrong"`; 422 `{field:"new_password"}`; 401 |
| POST | `/api/auth/logout` | none | 204, empty | 401 |
| GET | `/api/auth/me` | none | `{id, email, role, tenant_id, tenant: {name}, channel: {provider, status, phone}}`. `channel.status` is `"none"` (provider and phone null) before any connect | 401 |

```json
// POST /api/auth/login {"email": "Asha@Example.com ", "password": "correct-horse-battery"} -> 200
{"token": "EXAMPLE_TOKEN_2_xxxxxxxxxxxx", "role": "owner", "tenant_id": 1}

// GET /api/auth/me as staff -> 200   (live seeded stack)
{"id": 10, "email": "staff@asha.demo", "role": "staff", "tenant_id": 8, "tenant": {"name": "Asha Kurtis"},
 "channel": {"provider": "unofficial", "status": "connected", "phone": "+919800000001"}}
```

### 2.3 Tenant settings and staff: `/api/tenant` (owner only)

| Method | Path | Body / query | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/tenant/settings` | none | Settings | 403 |
| PATCH | `/api/tenant/settings` | any subset of SettingsIn | Settings (after update) | 422 field (`vpa`, `template_map`); 422 pydantic (ranges) |
| GET | `/api/tenant/staff` | none | `[{id, email, role}]`, owner included, ordered by id | 403 |
| POST | `/api/tenant/staff` | `email: string (≤254, not format-checked)`, `password: string (≥10)` | 201 `{id, email, role:"staff"}` | 409 `"Email already in use"` (case-insensitive, across all tenants); 422 `{field:"password"}` |
| DELETE | `/api/tenant/staff/{user_id}` | none | 204 | 400 `"The owner cannot be removed"`; 404 |
| PUT | `/api/tenant/staff/{user_id}/password` | `password: string (≥10, ≤200)` | 204. For a staff member who forgot their password: sets it and **signs them out everywhere**. Tell them the new password yourself (nothing is sent) | 400 `"Use Account to change your own password"` (owner as target); 422 `{field:"password"}`; 404 |

**SettingsIn** (all optional; `null` or omitted fields are left unchanged):

| Field | Type | Rules |
|---|---|---|
| `name` | string | Shop name. Trimmed, 1–200 chars (blank is a 422) |
| `vpa` | string | UPI ID; ≤ 100 chars; trimmed; regex `^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}$` |
| `payee_name` | string | Name shown on the UPI app. Trimmed, 1–100 chars |
| `cod_allowed` | bool | Enables the cash-on-delivery question in the bot |
| `reminder_delay_hours` | int 1–72 | Hours before the single unpaid reminder (default 6) |
| `bot_daily_cap` | int 1–200 | Bot replies per buyer per day before handoff (default 20) |
| `template_map` | `{event: {name: string, language: string = "en"}}` | **Replaces the whole map.** Events allowed: `order_paid`, `order_shipped`, `order_delivered`, `order_cancelled`, `payment_reminder`. Used only by the official provider outside the 24h window. `{}` clears it |

Staff `email` is not format-checked by the server: validate it on the client.

```json
// GET /api/tenant/settings -> 200
{"id": 1, "name": "Asha Kurtis", "vpa": "asha@okicici", "payee_name": "Asha", "cod_allowed": false,
 "reminder_delay_hours": 6, "bot_daily_cap": 20, "template_map": {}}

// PATCH /api/tenant/settings {"template_map": {"order_shipped": {"name": "order_shipped_v1", "language": "en"}}} -> 200
{"id": 1, "name": "Asha Kurtis", "vpa": "asha@okicici", "payee_name": "Asha", "cod_allowed": true,
 "reminder_delay_hours": 4, "bot_daily_cap": 20,
 "template_map": {"order_shipped": {"name": "order_shipped_v1", "language": "en"}}}

// PATCH {"vpa": "nope"} -> 422
{"detail": {"field": "vpa", "message": "vpa: must look like name@bank, e.g. asha@okicici"}}

// PATCH {"template_map": {"foo": {"name": "x"}}} -> 422
{"detail": {"field": "template_map", "message": "unknown events ['foo']; allowed ['order_cancelled', 'order_delivered', 'order_paid', 'order_shipped', 'payment_reminder']"}}

// PATCH {"bot_daily_cap": 0} -> 422
{"detail": [{"type": "greater_than_equal", "loc": ["body", "bot_daily_cap"], "msg": "Input should be greater than or equal to 1", "input": 0, "ctx": {"ge": 1}}]}

// POST /api/tenant/staff {"email": "ravi@example.com", "password": "staff-password-1"} -> 201
{"id": 2, "email": "ravi@example.com", "role": "staff"}

// POST /api/tenant/staff {"email": "x@example.com", "password": "short"} -> 422
{"detail": {"field": "password", "message": "password: must be at least 10 characters"}}
```

### 2.4 WhatsApp channel: `/api/channel` (owner only)

A tenant has at most one channel. `provider` is `official` (Meta Cloud API credentials) or `unofficial` (scan a QR from the phone; ban risk).

| Method | Path | Body | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/channel` | none | Channel (DB only, cheap) | 403 |
| POST | `/api/channel/connect` | ConnectIn | Channel, plus `qr` (unofficial) | 409 `"Disconnect the current number first"` (status is connecting, connected or needs_qr); 422 `{field:"accept_ban_risk"}`; 422 `{field:"credentials"}` (missing, or Meta rejected/unreachable); 502 gateway |
| GET | `/api/channel/qr` | none | `{qr, status}` (**calls the gateway each time**) | 404 `"No unofficial channel waiting for a QR scan"` (none, official, or disconnected); 502 |
| POST | `/api/channel/refresh` | none | Channel (re-reads gateway state; only ever upgrades to `connected`) | 502 |
| POST | `/api/channel/disconnect` | none | Channel with `status:"disconnected"` | 404 `"No connected number"` |

**ConnectIn:** `provider: "official"|"unofficial"` (required). `accept_ban_risk: bool = false` must be `true` for unofficial. `phone_number_id`, `access_token` and `waba_id` (strings) are all required for official.

**Channel:** `{provider, status, phone, ban_risk_notice}`. `ban_risk_notice` is the warning text while there is no channel or the provider is `unofficial`, and `null` for `official` (G18). With no channel at all: `{provider: null, status: "none", phone: null, ban_risk_notice}`. Show the notice wherever it is non-null.

```json
// GET /api/channel (never connected) -> 200
{"provider": null, "status": "none", "phone": null, "ban_risk_notice": "The unofficial connection drives WhatsApp Web. It is against WhatsApp's terms and the number can be banned, especially if it messages people who did not write first. Use the official Cloud API for anything beyond a pilot."}

// POST /api/channel/connect {"provider": "unofficial"} -> 422
{"detail": {"field": "accept_ban_risk", "message": "The unofficial connection drives WhatsApp Web. ... (same notice)"}}

// POST /api/channel/connect {"provider": "official"} -> 422
{"detail": {"field": "credentials", "message": "phone_number_id, access_token and waba_id are required"}}

// POST /api/channel/connect {"provider": "unofficial", "accept_ban_risk": true} -> 200   (qr value is the fake gateway's)
{"provider": "unofficial", "status": "connecting", "phone": null, "ban_risk_notice": "The unofficial connection drives WhatsApp Web. ... (same notice)", "qr": "data:image/png;base64,QR"}

// GET /api/channel/qr -> 200   (real value: a PNG data URL, rotates about every 20 s per the README pilot notes)
{"qr": "data:image/png;base64,QR2", "status": "connecting"}

// POST /api/channel/refresh -> 200   (phone fills in from the gateway's connection webhook)
{"provider": "unofficial", "status": "connected", "phone": null, "ban_risk_notice": "The unofficial connection drives WhatsApp Web. ... (same notice)"}

// POST /api/channel/disconnect -> 200
{"provider": "unofficial", "status": "disconnected", "phone": null, "ban_risk_notice": "The unofficial connection drives WhatsApp Web. ... (same notice)"}
```

Notes:

- `qr` may be `null` if the gateway didn't include one. In that case, call `GET /api/channel/qr`.
- Official connect verifies the credentials with Meta and returns `status: "connected"` and `phone` straight away. There is no QR.
- `needs_qr` (the phone logged out, or the QR timed out): the code allows `GET /api/channel/qr`, so show its QR to re-scan. (Inferred) Evolution returns a fresh QR for a logged-out instance; this wasn't exercised. If it fails, disconnect and connect again (connect needs a disconnect first).
- Reconnecting with the other provider keeps contacts, messages and orders.

### 2.5 Contacts and chats: `/api/contacts`

| Method | Path | Query / body | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/contacts` | `q?: string` (≤100; substring of phone or name, case-insensitive), `needs_reply?: bool` (`true` = the bot handed the chat over and is still paused, the "Needs reply" tab; staff takeovers are left out, Q5; `false` = every other chat), `limit=50` (1–200), `offset=0` (≥0) | `[Contact + order_count + last_message]`, sorted by `last_inbound_at` desc (nulls last), then id desc; `X-Total-Count` header | 401 |
| GET | `/api/contacts/{id}/messages` | `before_id?: int` **or** `after_id?: int`, `limit=50` (≤200) | `{contact, messages}`, always **oldest first**. Default / `before_id`: the newest `limit` messages (older than `before_id`). `after_id`: the first `limit` messages newer than `after_id` (G12), for polling. If both are sent, `after_id` wins | 404 |
| POST | `/api/contacts/{id}/messages` | `text: string` (≤ 4096 chars; trimmed, non-empty) | 201 Message | 422 `"Empty message"`; 409 `{reason}` (§3.7); 404 |
| POST | `/api/contacts/{id}/takeover` | none | Contact, bot paused for 24 h from now | 404 |
| POST | `/api/contacts/{id}/resume` | none | Contact, `bot_paused_until: null`; also resets the bot conversation to fresh. Messages the buyer sent while paused are never answered by the bot afterwards | 404 |
| DELETE | `/api/contacts/{id}` | none (**owner only, irreversible**) | 204. Erases the buyer's personal data for a privacy request: deletes the chat, sets `phone` to `erased-<id>`, `name` null, `opt_in` `out`; their orders stay with `buyer_name: "Erased buyer"` and no address/location. If the buyer writes again they appear as a new contact. Confirm with a typed-name dialog. Separately, the server deletes chat messages older than 180 days, so a thread can start mid-conversation | 403 staff; 404 |

Behaviour to know:

- **Replying does not pause the bot.** If staff reply while the bot is active, the bot keeps answering the buyer's next messages. (Inferred UI rule:) offer "Take over" in the composer, and call `takeover` before the first manual reply unless the contact is already paused.
- A reply refused with `gateway_error` is still stored as a `failed` outbound message, so it shows up in the thread on the next fetch.
- `bot_paused_until` and `paused_reason` are returned only while the pause is in effect (else both `null`). `paused_reason` tells a bot handoff (`asked`, `not_understood`, `daily_cap`) from a manual pause (`takeover`); chats paused before 2026-12-30 have a `null` reason until their next pause.
- `last_message` (list only) is the newest message in the chat, either direction: `{id, direction, type, text, created_at}`, or `null` for a contact with no messages (or whose messages were pruned). `text` is null for images, locations and other non-text types: show "Photo", "Location" and so on.
- Messages the seller types on the phone (unofficial provider) appear in the thread as `direction: "out"`, `category: "service"`, `status: "sent"`.

```json
// GET /api/contacts -> 200
// live seeded stack, 2026-12-30 (pay link shortened)
[{"id": 80, "phone": "+919811110001", "name": "Priya", "last_inbound_at": "2026-12-30T07:42:54.032624Z", "opt_in": "unknown", "bot_paused_until": null, "paused_reason": null, "order_count": 2,
  "last_message": {"id": 231, "direction": "out", "type": "text", "text": "Order #9 placed! Total ₹2,598.\nPay with any UPI app here: <pay link>\nReply PAID once you've paid.", "created_at": "2026-12-30T07:42:59.085832Z"}},
 {"id": 86, "phone": "+919811110003", "name": "Meena", "last_inbound_at": "2026-12-30T07:16:54.038500Z", "opt_in": "unknown", "bot_paused_until": "2026-12-31T07:16:54.038499Z", "paused_reason": "asked", "order_count": 0,
  "last_message": {"id": 227, "direction": "out", "type": "text", "text": "Sure, the seller will reply to you here soon.", "created_at": "2026-12-30T07:16:59.038876Z"}}]

// GET /api/contacts/1/messages?limit=4 -> 200
{"contact": {"id": 1, "phone": "+919811110001", "name": "Priya", "last_inbound_at": "2026-12-29T08:40:02.754867Z", "opt_in": "unknown", "bot_paused_until": null},
 "messages": [
  {"id": 14, "direction": "in",  "type": "text", "text": "1", "media_url": null, "location": null, "status": "received", "category": null, "created_at": "2026-12-29T08:40:02.734235Z"},
  {"id": 15, "direction": "out", "type": "text", "text": "Order #1 placed! Total ₹1,698.\nPay with any UPI app here: http://localhost:8000/pay/EXAMPLE_TOKEN_1_xxxxxxxxxxxx\nReply PAID once you've paid.", "media_url": null, "location": null, "status": "sent", "category": "service", "created_at": "2026-12-29T08:40:02.749133Z"},
  {"id": 16, "direction": "in",  "type": "text", "text": "PAID", "media_url": null, "location": null, "status": "received", "category": null, "created_at": "2026-12-29T08:40:02.753367Z"},
  {"id": 17, "direction": "out", "type": "text", "text": "Thanks! We'll check the payment for order #1 and confirm shortly.", "media_url": null, "location": null, "status": "sent", "category": "service", "created_at": "2026-12-29T08:40:02.764956Z"}]}

// POST /api/contacts/1/messages {"text": "Hi Priya, thanks!"} -> 201
{"id": 33, "direction": "out", "type": "text", "text": "Hi Priya, thanks!", "media_url": null, "location": null, "status": "sent", "category": "service", "created_at": "2026-12-29T08:40:02.893092Z"}

// POST /api/contacts/1/messages (buyer last wrote 30 h ago) -> 409
{"detail": {"reason": "outside_window"}}

// POST /api/contacts/1/takeover -> 200
{"id": 1, "phone": "+919811110001", "name": "Priya", "last_inbound_at": "2026-12-29T08:40:02.754867Z", "opt_in": "unknown", "bot_paused_until": "2026-12-30T08:40:02.905335Z"}
```

Thread paging: to load older messages, pass `before_id = messages[0].id`. An empty `messages` array means the start of the thread. To poll for new ones, pass `after_id = <last message id you hold>` and append the result. If a poll returns exactly `limit` rows, poll again at once. **`after_id` never returns messages you already hold**, so their `status` ticks (sent → delivered → read, or failed) won't change through it: refetch the latest page (no `after_id`) on window focus and about every 30 s, and replace the held copies by `id`.

### 2.6 Products: `/api/products` (owner and staff)

| Method | Path | Query / body | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/products` | `include_hidden=true` (default true) | `[Product]` ordered by id (no pagination) | 401 |
| POST | `/api/products` | ProductIn | 201 Product | 409 `{field:"code"}`; 422 pydantic |
| GET | `/api/products/{id}` | none | Product | 404 |
| PUT | `/api/products/{id}` | ProductIn (**full replace**) | Product | 409, 422, 404 |
| PATCH | `/api/products/{id}/sold-out` | `sold_out: bool` | Product | 404, 422 |
| DELETE | `/api/products/{id}` | none | 204 (past orders keep their line snapshot; an uploaded image is deleted) | 404 |
| PUT | `/api/products/{id}/image` | **Raw file bytes** as the body (not multipart, not JSON): JPEG, PNG, WebP or AVIF, **≤ 1 MB**. Set `Content-Type` to the file's type | Product with `image_url: "{APP_PUBLIC_URL}/media/products/<random>.<jpg\|png\|webp\|avif>"`. Replaces (and deletes) any earlier upload | 415 `"Send a JPEG, PNG, WebP or AVIF image"` (judged from the bytes, not the header; no SVG or GIF); 413 over 1 MB; 404 |
| DELETE | `/api/products/{id}/image` | none | Product with `image_url: null` (an uploaded file is deleted; an https link is just cleared) | 404 |
| POST | `/api/products/{id}/images` | Raw file bytes, same rules as `PUT …/image`. Adds one extra photo after the main one | Product with the new photo appended to `images` | 415 and 413 as above; 409 `"A product can have a main photo and 5 more"` at 5 extras; 404 |
| DELETE | `/api/products/{id}/images/{name}` | none. `{name}` is the file name, the last part of the photo's URL (for example `<random>.jpg`) | Product without that photo; the file is deleted | 404 `"No such photo"` (also for the main photo: use `DELETE …/image`) |

Image upload (G14): **downsize on the client before uploading** (canvas, longest side about 1600 px, JPEG or WebP at quality 0.8; phone photos are usually 2–5 MB). The 1 MB limit is the app-wide body cap, also set in the proxy. The image is public at its URL (WhatsApp link previews need that); file names are random.

**ProductIn:**

| Field | Type | Rules |
|---|---|---|
| `code` | string, required | Trimmed; letters and digits, 1–20 chars; unique per seller, **case-insensitive**; `more` is reserved (bot keyword) |
| `name` | string, required | 1–200 chars |
| `price` | decimal, required | **Rupees**, > 0 and ≤ 1,000,000; rounded half-up to paise. JSON number or string (`"799.00"`, `349.5`) |
| `description` | string or null | No limit |
| `image_url` | string or null | Must start with `https://`, or be the product's own uploaded URL unchanged (http in dev); `""` becomes null. Changing it deletes an earlier upload. Another product's uploaded URL → 422 `{field: "image_url"}`. Upload with `PUT /{id}/image` |
| `options` | string[] | ≤ 20 items, each ≤ 100 chars, trimmed, blanks dropped |
| `hidden` | bool = false | Hidden products are not offered by the bot |
| `sold_out` | bool = false | Still listed in the bot menu as SOLD OUT, but it can't be ordered |

> **PUT is a full replace.** Any field you omit is reset to its default: a captured PUT without `description` and `image_url` cleared both, and an omitted `sold_out` becomes `false`. The edit form must always send every field.

**Product (response):** `{id, code, name, price, price_paise, description, image_url, images, options, hidden, sold_out, order_link}`. `images` is every photo in display order: `image_url` first (when set), then up to 5 extras added with `POST …/images`; `[]` when there are none. Extras are upload-only: `ProductIn` has no field for them, and a product `PUT` leaves them alone. `order_link` is a `wa.me` link to the seller's WhatsApp number with "Hi! I want to order <code>" prefilled. It is `null` while there is no channel phone.

```json
// POST /api/products {"code": "K12", "name": "Blue cotton kurta", "price": "799.00", "description": "Hand block print",
//                     "image_url": "https://example.com/k12.jpg", "options": ["S", "M", " L ", ""]} -> 201
{"id": 1, "code": "K12", "name": "Blue cotton kurta", "price_paise": 79900,
 "description": "Hand block print", "image_url": "https://example.com/k12.jpg", "images": ["https://example.com/k12.jpg"], "options": ["S", "M", "L"],
 "hidden": false, "sold_out": false, "order_link": "https://wa.me/919800000000?text=Hi%21%20I%20want%20to%20order%20K12"}

// POST {"code": "k12", ...} -> 409
{"detail": {"field": "code", "message": "Code k12 is already used by another product"}}

// POST {"code": "MORE", ...} -> 422
{"detail": [{"type": "value_error", "loc": ["body", "code"], "msg": "Value error, MORE is reserved for the bot, pick another code", "input": "MORE", "ctx": {"error": {}}}]}

// POST {"image_url": "http://x", ...} -> 422
{"detail": [{"type": "value_error", "loc": ["body", "image_url"], "msg": "Value error, must be an https URL", "input": "http://x", "ctx": {"error": {}}}]}

// PATCH /api/products/1/sold-out {"sold_out": true} -> 200
{"id": 1, "code": "K12", "name": "Blue cotton kurta", "price_paise": 84900, "description": null, "image_url": null,
 "images": [], "options": ["S", "M", "L"], "hidden": false, "sold_out": true, "order_link": "https://wa.me/919800000000?text=Hi%21%20I%20want%20to%20order%20K12"}
```

### 2.7 Orders: `/api/orders` (owner and staff)

Orders are created only by the WhatsApp bot. There is no create endpoint.

| Method | Path | Query / body | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/orders` | OrderFilters, `limit=50` (1–200), `offset=0` (≥0) | `[Order]` newest first (by id); `X-Total-Count` header | 422 bad filter |
| GET | `/api/orders/export.csv` | OrderFilters | `text/csv` attachment `orders.csv`, newest first, up to 10,000 rows. Header `X-Export-Truncated: true` when more matched: tell the user to narrow the dates. Buyer-typed cells starting with `= + - @` are prefixed with `'` so spreadsheets don't run them as formulas | 401 |
| GET | `/api/orders/{id}` | none | Order | 404 |
| POST | `/api/orders/{id}/status` | `status: OrderStatus`, `tracking?: string (≤200)` | `{status, buyer_notified, not_notified_reason}` | 409 illegal move; 422; 404 |

**OrderFilters** (query, all optional, combined with AND; G13):

| Param | Type | Meaning |
|---|---|---|
| `status` | OrderStatus | Exact status |
| `contact_id` | int | One buyer's orders (chat side panel) |
| `q` | string ≤ 100 | Case-insensitive substring of buyer name or phone, **or** the exact order number (`12` or `#12`, URL-encode `#` as `%23`) |
| `created_from` | date `YYYY-MM-DD` | Orders created on or after this IST date |
| `created_to` | date `YYYY-MM-DD` | Orders created on or before this IST date (inclusive) |

- CSV needs the bearer header, so a plain `<a href>` won't work. Fetch it with the header, then download the blob.
- `tracking` is saved only on a move to `shipped`.
- **The status change stands even if the buyer can't be told.** Show a success toast. If `buyer_notified` is false, add a warning with the reason (§3.7).

**Order:**

| Field | Type | Notes |
|---|---|---|
| `id` | int | Global id (use in URLs) |
| `number` | int | Per-seller sequence: show as `#12` |
| `status` | OrderStatus | §3.1 |
| `payment_method` | `"upi"`\|`"cod"` | |
| `total_paise` | int | `169800` = ₹1,698.00 |
| `buyer` | `{contact_id, name, phone}` | `name` is what the buyer typed in the chat. `phone` comes from the contact |
| `address` | string or null | null when the buyer shared a location pin |
| `location` | `{lat, lng, name, address}` or null | From a WhatsApp location pin |
| `tracking` | string or null | |
| `created_at` | datetime | |
| `updated_at` | datetime | Last change to the row (status, tracking, reminder) (G19) |
| `age_hours` | number, 1 decimal | Server-computed |
| `items` | `[{code, name, option, quantity, unit_price_paise, line_total_paise}]` | Snapshot at order time. Today the bot always makes 1 line |
| `allowed_next` | OrderStatus[] | **Staff moves allowed now.** Drive action buttons from this, never from a client-side table |
| `pay_link` | string or null | https buyer pay page (UPI only) |

```json
// GET /api/orders -> 200
[{"id": 2, "number": 2, "status": "confirmed", "payment_method": "cod", "total_paise": 34950,
  "buyer": {"contact_id": 9, "name": "Rahul", "phone": "+919811110002"}, "address": "22 Park Street, Kolkata 700016",
  "location": null, "tracking": null, "created_at": "2026-12-29T09:19:59.845847Z", "updated_at": "2026-12-29T09:19:59.845847Z", "age_hours": 0.0,
  "items": [{"code": "D7", "name": "Dupatta", "option": null, "quantity": 1, "unit_price_paise": 34950, "line_total_paise": 34950}],
  "allowed_next": ["shipped", "cancelled"], "pay_link": null},
 {"id": 1, "number": 1, "status": "payment_claimed", "payment_method": "upi", "total_paise": 169800,
  "buyer": {"contact_id": 1, "name": "Priya Sharma", "phone": "+919811110001"}, "address": "Flat 4B, Lake View, MG Road, Pune 411001",
  "location": null, "tracking": null, "created_at": "2026-12-29T09:19:59.738215Z", "updated_at": "2026-12-29T09:19:59.756959Z", "age_hours": 0.0,
  "items": [{"code": "K12", "name": "Blue cotton kurta", "option": "M", "quantity": 2, "unit_price_paise": 84900, "line_total_paise": 169800}],
  "allowed_next": ["paid", "awaiting_payment", "cancelled"],
  "pay_link": "http://localhost:8000/pay/EXAMPLE_TOKEN_3_xxxxxxxxxxxx"}]

// POST /api/orders/1/status {"status": "delivered"} -> 409
{"detail": "Cannot move order #1 from payment_claimed to delivered"}

// POST /api/orders/2/status {"status": "shipped"} -> 200
{"status": "shipped", "buyer_notified": true, "not_notified_reason": null}

// POST /api/orders/1/status {"status": "shipped", "tracking": "DTDC D123456789"} -> 200  (buyer's last message was over 24 h ago)
{"status": "shipped", "buyer_notified": false, "not_notified_reason": "outside_window"}

// GET /api/orders?status=bogus -> 422
{"detail": [{"type": "literal_error", "loc": ["query", "status"], "msg": "Input should be 'awaiting_payment', 'payment_claimed', 'confirmed', 'paid', 'shipped', 'delivered' or 'cancelled'", "input": "bogus", "ctx": {"expected": "..."}}]}
```

CSV (captured):

```
number,created_at,status,payment_method,total,buyer_name,phone,items,address,tracking
2,2026-12-29T08:40:02.846236+00:00,shipped,cod,349.50,Rahul,+919811110002,D7 Dupatta x1,"22 Park Street, Kolkata 700016",
1,2026-12-29T08:40:02.740185+00:00,shipped,upi,1698.00,Priya Sharma,+919811110001,K12 Blue cotton kurta (M) x2,"Flat 4B, Lake View, MG Road, Pune 411001",DTDC D123456789
```

### 2.7a Dashboard: `/api/dashboard` (owner and staff, G8)

| Method | Path | Body | 2xx | Errors |
|---|---|---|---|---|
| GET | `/api/dashboard` | none | Dashboard | 401 |

| Field | Meaning |
|---|---|
| `today.orders` | Orders created since IST midnight, any status |
| `today.revenue_paise` | Sum of today's orders now in `confirmed` (COD), `paid`, `shipped` or `delivered`. Cancelled and unpaid orders are excluded (definition still open: §9 Q4) |
| `awaiting_payment` | `{count, total_paise}` of all orders in `awaiting_payment`, any date |
| `payment_claimed` | Count of orders the buyer says are paid ("payments to verify"), any date |
| `to_ship` | Count of `paid` + `confirmed` orders, any date |
| `pending_handoffs` | Chats where the bot handed over and is still paused, the same set as `GET /api/contacts?needs_reply=true`. Staff takeovers are not counted (Q5) |
| `channel` | `{provider, status, phone}`, as in `/api/auth/me` |
| `tz` | Always `"Asia/Kolkata"` |

```json
// GET /api/dashboard -> 200   (live seeded stack, Asha)
{"today": {"orders": 3, "revenue_paise": 89900}, "awaiting_payment": {"count": 2, "total_paise": 319700},
 "payment_claimed": 1, "to_ship": 2, "pending_handoffs": 1,
 "channel": {"provider": "unofficial", "status": "connected", "phone": "+919800000001"}, "tz": "Asia/Kolkata"}
```

### 2.8 Pay (public): `/api/pay` (built, G6)

There is no login: the 43-char pay token (the last segment of an order's `pay_link`) is the credential. A token shorter than 32 chars never matches.

| Method | Path | 2xx | Errors |
|---|---|---|---|
| GET | `/api/pay/{token}` | Pay object; `Cache-Control: no-store` | 404 `"Not found"` (unknown, short, or COD order, or 30 days after the order was delivered or cancelled) |
| POST | `/api/pay/{token}/claim` | Pay object with `status: "payment_claimed"`. Same as the buyer replying PAID: emits `order.status_changed` with `actor: "buyer"`, and no WhatsApp message is sent | 409 `"Cannot move order #N from <status> to payment_claimed"` unless `awaiting_payment`; 404 |

**Pay object:** `{payee_name, vpa, seller_name, number, status, total_paise, items: [{name, option, quantity, line_total_paise}], upi_intent, qr_svg}`. `upi_intent` (`upi://pay?...`, the button link) and `qr_svg` (SVG data URL, use as `<img src>`) are set only while `status` is `awaiting_payment`, else `null`.

```json
// GET /api/pay/<token> -> 200   (qr_svg truncated)
{"payee_name": "Asha", "vpa": "asha@okicici", "seller_name": "Asha Kurtis", "number": 1, "status": "awaiting_payment",
 "total_paise": 169800, "items": [{"name": "Blue cotton kurta", "option": "M", "quantity": 2, "line_total_paise": 169800}],
 "upi_intent": "upi://pay?pa=asha%40okicici&pn=Asha&am=1698.00&cu=INR&tn=Order%20%231",
 "qr_svg": "data:image/svg+xml;charset=utf-8,%3Csvg%20xmlns%3D..."}

// POST /api/pay/<token>/claim -> 200
{"payee_name": "Asha", "vpa": "asha@okicici", "seller_name": "Asha Kurtis", "number": 1, "status": "payment_claimed",
 "total_paise": 169800, "items": [{"name": "Blue cotton kurta", "option": "M", "quantity": 2, "line_total_paise": 169800}],
 "upi_intent": null, "qr_svg": null}

// POST /api/pay/<token>/claim again -> 409
{"detail": "Cannot move order #1 from payment_claimed to payment_claimed"}

// GET /api/pay/xxxxxxxx… -> 404
{"detail": "Not found"}
```

### 2.9 Buyer: `/api/buyer` (built, G4–G5)

A buyer token from `otp/verify`, sent as `Authorization: Bearer <token>`. It is a different audience from seller tokens: each gets 401 on the other's routes. Request bodies, error shapes and the BuyerOrder object are in §6 G4 and G5.

| Method | Path | Auth | 2xx | Errors |
|---|---|---|---|---|
| POST | `/api/buyer/otp/request` | none | 202 `{phone, expires_in, resend_after}` | 422 phone; 429 `rate_limited` + `Retry-After`; 503 `otp_unavailable` |
| POST | `/api/buyer/otp/verify` | none | 200 `{token, phone}` | 400 `invalid_code` (with `attempts_left`) or `expired`; 422 (code not 6 digits) |
| POST | `/api/buyer/logout` | buyer | 204 | 401 |
| GET | `/api/buyer/orders?limit&offset` | buyer | `[BuyerOrder]` newest first + `X-Total-Count`; `limit` default 50, capped at 200 | 401 |
| GET | `/api/buyer/orders/{id}` | buyer | BuyerOrder + `timeline` | 401; 404 `"Not found"` |

---

## 3. Data models and enums (as the UI sees them)

### 3.1 Order status and transitions (`app/orders.py` `TRANSITIONS`)

| Status | Starts when | Next status → who may move it | Buyer gets a WhatsApp message on entering? | Label (proposed) | Nova tone (proposed) |
|---|---|---|---|---|---|
| `awaiting_payment` | UPI order placed | `payment_claimed` → **buyer**; `paid` → staff; `cancelled` → staff | No (the pay link is sent by the bot at creation) | Awaiting payment | warn |
| `payment_claimed` | Buyer replied PAID or sent a screenshot | `paid` → staff; `awaiting_payment` → staff (money not received); `cancelled` → staff | No | Payment to verify | warn |
| `confirmed` | COD order placed | `shipped` → staff; `cancelled` → staff | No | Confirmed (COD) | ok |
| `paid` | Staff confirmed payment | `shipped` → staff; `cancelled` → staff | **Yes** | Paid | ok |
| `shipped` | Staff | `delivered` → staff | **Yes** (with tracking if set) | Shipped | ok |
| `delivered` | Staff | final | **Yes** | Delivered | ok |
| `cancelled` | Staff | final | **Yes** | Cancelled | bad |

- "staff" means any logged-in seller user, owner or staff. Owners have no extra order powers.
- The buyer's only move (`awaiting_payment → payment_claimed`) happens by replying PAID to the bot, or through `POST /api/pay/{token}/claim` (§2.8).
- After `shipped`, an order can't be cancelled.
- Always show the text label next to the colour, never colour alone.

Buyer message texts (from `BUYER_NOTICES`): paid "Payment received for order #N. Thank you! We'll ship it soon."; shipped "Order #N has been shipped. Tracking: …"; delivered "Order #N is delivered. Hope you love it!"; cancelled "Order #N has been cancelled. Message us if this is a mistake."

One unpaid reminder is sent automatically (n8n cron every 15 min) for UPI orders still `awaiting_payment` after `reminder_delay_hours`, unless the buyer opted out. The UI can't see whether it was sent: `reminded_at` is not exposed.

### 3.2 Payment methods

| Value | Meaning |
|---|---|
| `upi` | Buyer pays the seller's own UPI ID through the pay link (button + QR). The platform never holds money. Starts `awaiting_payment` |
| `cod` | Cash on delivery. Offered by the bot only when `cod_allowed` is true. Starts `confirmed`, and `pay_link` is null |

### 3.3 Product options

`options: string[]` is a flat list of variant choices (sizes, colours). There are no per-option prices or stock. The bot asks "Which option?" as a numbered list when the list is non-empty. The chosen value is stored on the order line as `items[].option`.

### 3.4 Contact

| Field | Values | Notes |
|---|---|---|
| `phone` | E.164 | Unique per seller |
| `name` | string or null | WhatsApp profile name |
| `last_inbound_at` | datetime or null | Opens the **24 h reply window**: free-text replies are allowed only within 24 h of this |
| `opt_in` | `unknown` \| `in` \| `out` | `out` after the buyer sends STOP. **Nothing sets `in` today.** Opted-out buyers get no reminders but still get order updates |
| `bot_paused_until` | datetime or null | Non-null means the bot is paused (handoff or takeover) |
| `paused_reason` | `asked` \| `not_understood` \| `daily_cap` \| `takeover` \| null | Why the bot is paused; `null` when not paused (or paused before this field existed). The first three are bot handoffs: the buyer asked for a person, the bot didn't understand twice, or the daily bot cap was hit. `takeover` is staff (or the service API) pausing the bot |
| `order_count` | int | List endpoint only |
| `last_message` | `{id, direction, type, text, created_at}` or null | List endpoint only |

**Bot state (internal, not exposed by the API).** The bot runs a per-contact conversation. The UI can only see "active" vs "paused".

| Stage (internal `bot_state.stage`) | Bot is waiting for |
|---|---|
| none | A product code (or `MORE` for the next menu page) |
| `option` | Option number |
| `qty` | Quantity 1–20 |
| `name` | Buyer name |
| `address` | Address (≥10 chars) or location pin |
| `payment` | UPI or COD (only if COD is allowed) |
| `confirm` | 1 = confirm, 2 = cancel |

Handoff reasons (internal, in the `handoff.requested` event only): `asked` (buyer sent HELP/human/agent/seller), `not_understood` (3 bad replies in a row), `daily_cap` (`bot_daily_cap` bot turns reached in the last 24 h, rolling). A handoff pauses the bot for 24 h and emails the owner. Bot state older than 24 h is dropped.

### 3.5 Message

| Field | Values |
|---|---|
| `direction` | `in` (buyer) \| `out` (bot, staff, seller's phone, or system notice) |
| `type` | `text` \| `image` \| `location` \| `template` (outbound template, official provider only) \| `other`: if `text` is null, an unsupported type (show "Unsupported message"); if `text` is set, a system notice to show as a centred note, e.g. `"[further messages dropped: too many in an hour]"` when a buyer sends over 100 messages in an hour |
| `text` | Message text, or the image caption |
| `media_url` | Images only: the gateway's URL (see Open questions: probably not renderable in a browser) |
| `location` | `{lat, lng, name, address}` for `location` |
| `status` | inbound: `received`; outbound: `sent` → `delivered` → `read`, or `failed` |
| `category` | outbound: `service` \| `utility` \| `marketing`; inbound: `null` |

The API doesn't say whether an outbound message came from the bot, a staff user or a notice. Known gap: on the official provider, delivered/read ticks don't update (Evolution 2.3.8 bug, README), so messages stay `sent`.

### 3.6 Channel

| `status` | Meaning | UI |
|---|---|---|
| `none` | Never connected (API-only value) | Show the connect choice |
| `connecting` | Instance created, waiting for the QR scan or the gateway | Show the QR (unofficial) and poll |
| `connected` | Live. `phone` set once known | Green state + number |
| `needs_qr` | Unofficial session logged out, refused, or QR timed out | Warn, show a fresh QR |
| `disconnected` | Owner disconnected | Show the connect choice (reconnect allowed) |

Provider: `official` (Cloud API, templates possible outside the 24 h window) and `unofficial` (QR, ban risk, can't send outside the window).

### 3.7 Send-refused reasons (`reason` in 409s, `not_notified_reason` on status changes)

| Value | Meaning | Suggested copy (proposed) |
|---|---|---|
| `no_channel` | WhatsApp is not connected | "WhatsApp isn't connected. Connect it in Settings." |
| `outside_window` | The buyer's last message was over 24 h ago, and there's no official template | "The buyer last wrote over 24 h ago. WhatsApp only allows a reply after they message again." |
| `not_opted_in` | Marketing send to a non-opted-in buyer (not reachable from the UI today) | n/a |
| `gateway_error` | Gateway/WhatsApp failed (stored as a failed message) | "Couldn't send. Try again." |
| `erased` | The buyer's data was erased (privacy request); there is no number to message | "This buyer's data was erased, so they can't be messaged." |

### 3.8 Settings and staff user

Settings: §2.3. Staff user: `{id, email, role}`.

---

## 4. Screen-to-endpoint map

Every screen has four states: **loading** (Nova `SkeletonLoader` in the final layout's shape), **empty**, **error** (normalised message + Retry; inline for 422), and **success** (`Toaster` for mutations). Only the screen-specific parts are listed below.

### Seller

| Screen | Endpoints | Fields shown | Empty | Error specifics | Success |
|---|---|---|---|---|---|
| **Login** | `POST /api/auth/login`, then `GET /api/auth/me` | email, password; a "Forgot password?" note (no route): "Staff: ask your shop owner to reset it. Owners: contact OrderPe support." | n/a | 401 inline "Wrong email or password"; 429 inline "Too many failed attempts. Try again in N min" from `Retry-After` (disable the button until then); 422 inline | Store the token, go to `next` or the dashboard |
| **Dashboard** | `GET /api/dashboard` (G8): counts and channel in one call, for both roles | Today's orders, revenue (₹), awaiting payment (count + ₹), payments to verify, to ship (paid + confirmed), pending handoffs, channel status banner | "No orders yet. Share a product's order link on Instagram." + link to Products | Per-card error with Retry | n/a |
| **Orders list** | `GET /api/orders?status&limit&offset`, `GET /api/orders/export.csv?status` | #number, buyer name, phone, items summary, total ₹, payment method, status chip, age | Per filter: "No orders awaiting payment" etc. | 422 is impossible if chips use the enum | n/a |
| **Order detail** | `GET /api/orders/{id}`, `POST /api/orders/{id}/status`; link to the chat `/chats/{buyer.contact_id}` | All Order fields, line items, address or map link from `location`, pay link (copy), tracking | n/a | 404 "Order not found"; 409 → refetch the order and show "This order changed. Refreshed." | Toast "Marked shipped". If `buyer_notified=false`, a warn toast with the §3.7 copy |
| **Products** | `GET /api/products`, `POST`, `PUT /{id}`, `PATCH /{id}/sold-out`, `DELETE /{id}`, `PUT /{id}/image` (raw bytes, after the product exists), `DELETE /{id}/image`, `POST /{id}/images`, `DELETE /{id}/images/{name}` | code, name, price ₹, options, image (upload with preview, or paste an https link), hidden, sold out, order link (copy) | "Add your first product. Buyers order by sending its code." | 409 inline on code; 422 inline per field; 415 "Use a JPEG, PNG, WebP or AVIF photo"; 413 should not happen after client-side downsizing | Toast; optimistic sold-out toggle |
| **Chats list** | `GET /api/contacts?q&needs_reply&limit&offset`; tabs All / Needs reply (`needs_reply=true`) | name or phone, last message preview (text, or "Photo" etc. from `type`, "You: " prefix when `direction` is `out`) and time, paused badge with reason ("Asked for a person", "Bot didn't understand", "Daily bot limit", "Taken over") and until, order count, opted-out badge | "No chats yet. Buyers appear here when they message your WhatsApp number." | Retry | n/a |
| **Chat thread** | `GET /api/contacts/{id}/messages?before_id&limit`, `POST …/messages`, `POST …/takeover`, `POST …/resume`, owner only: `DELETE /api/contacts/{id}` ("Erase buyer data" in an overflow menu, typed-name confirm, then back to Chats list); buyer's orders via `GET /api/orders?contact_id={id}` | Nova `ChatBubbles` (in/out, time, status ticks, failed marker), image/location/other renderers, `Composer`, bot state (Active / Paused until …), 24 h window state from `last_inbound_at` | "No messages" | 409 `outside_window` → disable the composer with the §3.7 copy; `no_channel` → link to WhatsApp connect; `gateway_error` → bubble shows failed | Bubble appended (refetch) |
| **WhatsApp connect** (owner) | `GET /api/channel`, `POST /connect`, `GET /qr`, `POST /refresh`, `POST /disconnect` | Status, provider, phone; Nova `Stepper`: choose provider → (unofficial) accept ban risk → scan QR / (official) enter 3 credentials → connected | Status `none` = the choose-provider step | 422 inline (consent, credentials); 409 → "Disconnect first"; 502 → "WhatsApp gateway unavailable. Try again." | Connected state + number |
| **Settings** (owner) | `GET/PATCH /api/tenant/settings` | Shop name, UPI ID, payee name, COD toggle, reminder delay (1–72 h), bot daily cap (1–200), template map (5 events × name/language) | n/a | 422 inline (`field` or `loc`) | Toast "Saved" |
| **Account** (owner and staff) | `POST /api/auth/password`; `POST /api/auth/logout` | current password, new password (≥10), confirm (client-side match) | n/a | 403 inline on current password; 422 inline on new password | Toast "Password changed. Other devices were signed out." The current token stays valid |
| **Staff** (owner) | `GET/POST /api/tenant/staff`, `DELETE /api/tenant/staff/{id}`, `PUT /api/tenant/staff/{id}/password` ("Reset password" per staff row; not on the owner's row) | email, role; add form (email, password ≥10); reset dialog (new password ≥10, confirm) | Only the owner listed: "Add staff to share the work." | 409 "Email already in use"; 422 password; 400 owner | Toast; after a reset: "Password reset. They have been signed out; share the new password with them." |

### Buyer (sign-in and orders: §2.9 and §6 G4–G5; codes come from the operator's WhatsApp number, or `BUYER_DEMO_OTP` in dev)

| Screen | Endpoints | Fields shown | Empty | Error specifics | Success |
|---|---|---|---|---|---|
| **Sign in** | `POST /api/buyer/otp/request`, `POST /api/buyer/otp/verify` | Phone (+91 default), 6-digit OTP, resend timer | n/a | 429 → countdown from `retry_after`; 400 `invalid_code` with attempts left; 400 `expired` → "Request a new code"; 503 `otp_unavailable` → "Sign-in isn't available yet" | Store the buyer token, go to My orders |
| **My orders** | `GET /api/buyer/orders` | Per order: seller name, #number, date, items summary, total ₹, status chip, "Pay now" only if `pay_token` is set and status is `awaiting_payment` | "No orders for +91 … yet." | 401 → sign in | n/a |
| **Order tracking** | `GET /api/buyer/orders/{id}` | Status `Stepper` (placed → payment → shipped → delivered, or cancelled), timeline with times, tracking text, items, address, seller WhatsApp link (`seller.whatsapp`, may be null), map link from `location` | n/a | 404 | n/a |
| **Pay** | `GET /api/pay/{token}` (public, no login), `POST /api/pay/{token}/claim` | Payee, VPA, amount ₹, "Pay with UPI app" (`upi_intent` link), QR (`qr_svg`), items, "I've paid" button | n/a | 404 "Payment link not valid"; already paid → status message instead of the pay button | "Thanks, the seller will confirm your payment." |

---

## 5. Polling (no WebSocket or SSE exists)

Use TanStack Query `refetchInterval` with `refetchIntervalInBackground: false`, so polling stops when the tab is hidden. All intervals are **proposed (inferred)**. Every call below is DB-only except `GET /api/channel/qr` and `POST /api/channel/refresh`, which call the gateway and can return 502. Treat a failed refresh as non-fatal and fall back to `GET /api/channel`. A seeded channel has no real gateway instance, so its refresh returns 502 unless the stack runs with `GATEWAY_FAKE=1` (G7).

| What | Endpoint | Interval | Stop when |
|---|---|---|---|
| Open chat thread | First load `GET /api/contacts/{id}/messages?limit=50`, then poll `?after_id=<last id>` and append | 3 s | Leaving the thread |
| Tick refresh in an open thread | `GET /api/contacts/{id}/messages?limit=50` (no `after_id`), merged by `id` | 30 s + on focus | Leaving the thread |
| Chats list | `GET /api/contacts` | 10 s | Leaving the screen |
| Channel status during connect | `POST /api/channel/refresh` (re-reads the gateway; the only way to reach `connected` under `GATEWAY_FAKE=1`, and it catches missed webhooks) | 5 s | `status` is `connected` |
| QR image | `GET /api/channel/qr` | 20 s (QR rotates about every 20 s per the README pilot notes) | `status` is `connected` or `disconnected` |
| Channel elsewhere (banner) | `GET /api/channel` | on page open | n/a |
| Orders list / dashboard | `GET /api/orders` / `GET /api/dashboard` | 30 s | n/a |
| Seller order detail | `GET /api/orders/{id}` | 15 s | Status is final |
| Buyer order tracking / My orders | `GET /api/buyer/orders[/{id}]` | 30 s | Status is final |
| Buyer pay screen | `GET /api/pay/{token}` | 10 s | Status is no longer `awaiting_payment` / `payment_claimed` |

Note: every authenticated request writes `sessions.last_used_at` (one DB commit per poll). That's fine for the pilot. Don't poll faster than this table.

---

## 6. Backend gaps and required changes

Each gap was checked against the code at `1dacc33`; anything not exercised is marked. Ranked by how much it blocks a working demo. Shapes in this section are **proposed** unless the gap is marked **Done**, in which case §2 describes the built contract.

### Tier A: blocks the demo

#### G1. Rebuild the running stack: **Done**

Rebuilt on 2026-12-29; the live OpenAPI now has the sold-out route. Rebuild again after pulling backend changes: `docker compose up -d --build app`.

#### G2. Same-origin access (no CORS): **decided, one domain** (Q10)

`app/main.py` adds no CORS middleware (only `app/web.py`'s body-size cap and security headers).

- **Recommended: same-origin proxy, zero backend change.**
  - Dev: Vite `server.proxy` sends `/api`, `/pay` and `/media` to `http://localhost:8100`.
  - Prod: serve the built SPA and the API behind one origin (reverse proxy routes `/api`, `/pay` and `/media` to the app, everything else to the SPA's static files with an `index.html` fallback; see `deploy/Caddyfile`). `/svc`, `/webhooks` and `/docs` must not be public, and with `APP_ENV=production` the app serves no `/docs` or `/openapi.json`. API responses carry `X-Frame-Options: DENY` and `X-Content-Type-Options: nosniff`; there is no CORS, so keep the SPA on the API's origin.
  - Bearer auth means no cookie or CSRF work either way.
- **Only if the origins must differ:** add `CORSMiddleware` with `allow_origins` from a new env var `CORS_ORIGINS` (comma-separated), `allow_methods=["*"]`, `allow_headers=["Authorization","Content-Type"]`, `expose_headers=["X-Total-Count","Retry-After","Content-Disposition"]`, `allow_credentials=False`.

#### G3. Demo seed script: **Done** (`scripts/seed_demo.py`)

The tenancy spec says "Self-serve signup is not offered", so demo sellers come from a seed script.

```bash
docker compose exec app python scripts/seed_demo.py           # refuses if demo sellers exist
docker compose exec app python scripts/seed_demo.py --reset   # deletes only the demo sellers (owner email ends in .demo), then re-seeds
```

Password for every login: `DEMO_PASSWORD` (default `orderpe-demo-1`).

| Seller | Logins | Setup |
|---|---|---|
| Asha Kurtis | `owner@asha.demo` (owner), `staff@asha.demo` (staff) | VPA `asha@okicici`, COD on, channel `connected` with phone `+919800000001` |
| Ravi Spices | `owner@ravi.demo` (owner) | VPA `ravi@okaxis`, COD off, channel `connected` with phone `+919800000002` |

What it creates:

- **Products.** Asha has 12 (more than 10, so the bot's MORE paging shows), with options on most, `K5` sold out and `S1` hidden. Ravi has 4. There are no images yet (Open question 9).
- **Orders.** Asha has 9 orders covering every status: `awaiting_payment` ×2 (one 2 days old and already reminded), `payment_claimed`, `confirmed` (COD with a location pin), `paid`, `shipped` (tracking `DTDC D1234567890`), `delivered` ×2 and `cancelled`, spread over the last 6 days. Ravi has 3. Orders are inserted oldest first, so the id-sorted list reads newest first. The status history is written as `order.created` / `order.status_changed` events with back-dated `occurred_at`, already marked `delivered` so n8n never receives them. Matching back-dated `order_status_history` rows feed the G5 timeline.
- **Chats.**
  - Priya's thread is a real bot conversation (the replies are generated by `app/bot.py`), ending in her unpaid order and pay link.
  - Neha sent a payment screenshot (`type: image`).
  - Rahul shared a location pin.
  - Meena asked for HELP and is paused (handoff).
  - Vikram sent STOP (`opt_in: out`).
  - Arjun's reply window is closed (last message 2 days ago).
  - Kavya has a `failed` outbound message.
  - Every seeded inbound message is marked as handled, so the bot never answers it.
- **Demo buyer `+919811110001`** (Priya) has orders with both sellers.
- **Never connect a real WhatsApp number to a demo seller.** The seeded buyer numbers look real (`+9198111100xx`), and payment reminders and order notices would go to them.
- The n8n reminder cron will remind the two unpaid Asha orders once they pass the 6 h delay. Without `GATEWAY_FAKE=1`, that adds a `failed` outbound message to those threads.
- At the end it prints each seller's bot webhook path (`/webhooks/evolution/<channel_id>/<secret>`) for triggering conversations (§7).

#### G4. Buyer auth (WhatsApp OTP): **Done** (`app/routers/buyer.py`), interim sender on the operator's number

Built from the OpenSpec change `add-buyer-auth` (archived at `openspec/changes/archive/2026-12-30-add-buyer-auth`, spec `openspec/specs/buyer-access`); shapes below were checked against the running stack. Buyers have no account: a session is tied to a phone number, and their orders are the per-seller `contacts` rows with that phone.

**Audience separation.** Buyer sessions live in their own table (`buyer_sessions`, 30-day sliding expiry), checked only by `current_buyer`. A seller token gets 401 on `/api/buyer/*` and a buyer token gets 401 on seller routes. Token format is the same opaque 43-char string as sellers'.

**Phone normalisation (server side):** spaces, dashes and brackets are stripped; exactly 10 digits get `+91`; the result must match `^\+\d{8,15}$` (the E.164 form stored in `contacts.phone`).

| Method | Path | Body | 2xx | Errors |
|---|---|---|---|---|
| POST | `/api/buyer/otp/request` | `{"phone": "98111 10001"}` | 202 `{"phone": "+919811110001", "expires_in": 300, "resend_after": 30}`. **Same answer whether or not the phone has orders** (no enumeration) | 422 `{field:"phone"}`; 429 `{"detail": {"reason": "rate_limited", "retry_after": 27}}` + `Retry-After` header; 503 `{"detail": {"reason": "otp_unavailable"}}` when no sender is configured (show "Sign-in isn't available yet") |
| POST | `/api/buyer/otp/verify` | `{"phone": "+919811110001", "code": "123456"}` | 200 `{"token": "<opaque>", "phone": "+919811110001"}`. Keep `phone` from here for the header: there is no `/api/buyer/me` | 400 `{"detail": {"reason": "invalid_code", "attempts_left": 2}}`; 400 `{"detail": {"reason": "expired"}}` (expired, already used, dead after 3 wrong tries, or never requested) → "Request a new code". An older code after a newer request counts as `invalid_code`: only the newest code is checked |
| POST | `/api/buyer/logout` | none | 204 | 401 |

- **Code:** 6 digits, stored hashed, 5 min TTL, single use. A new request invalidates older codes.
- **Rate limits** (counted in the database, so every worker agrees): request 1 per 30 s and 5 per hour **per phone**; verify 3 wrong tries per code (`attempts_left` 2, 1, then 0); 10 wrong tries on a phone in 24 hours → request answers 429 `rate_limited` until the oldest ages out. There is no per-IP limit (behind a proxy every client shares one IP). The limits also apply to the demo code, so the frontend gets 429 after 5 sign-ins per hour on one phone; use a different seeded buyer phone when testing.
- **401 handling:** same rule as sellers but separate: on a 401 from `/api/buyer/*`, clear `orderpe.buyer.token` and go to buyer sign-in.
- **Dev OTP:** env `BUYER_DEMO_OTP=000000`. When set, nothing is sent and that code works, through the normal limits and expiry, for any phone that no real seller knows. If a seller whose owner email doesn't end in `.demo` has the phone as a contact, a real code is sent instead (or 503 `otp_unavailable` without a sender). With `APP_ENV=production` the app **refuses to start** while it is set. It still lets anyone read any buyer's orders and address, so never set it on a stack that holds real buyers, production or not.
- **Sender, interim (Q1, 2026-12-30):** codes are sent as plain WhatsApp text from the operator's own number, an Evolution instance named in `BUYER_OTP_INSTANCE`, never from a seller's channel. Only phones some seller knows get a message, but the answer is 202 either way. A failed send also gets 202: the buyer taps Resend after 30 s. Over 200 sends in an hour, every request answers 503 `otp_unavailable`, as does a stack with neither `BUYER_OTP_INSTANCE` nor `BUYER_DEMO_OTP`. UI copy for a missing code: "Didn't get it? Check the number, wait 30 s and resend." The API doesn't change when the sender does. Options for the permanent sender:

  | Option | Works with | Notes |
  |---|---|---|
  | a. Platform-owned **official** number + an approved Meta *authentication* template | Any buyer | Proper route; the interim uses the same idea on an unofficial number. Needs a Meta business setup, a new "platform channel" config, and a new `authentication` message category |
  | b. **Reverse OTP**: the buyer taps `wa.me/<platform number>?text=LOGIN 123456`, and the inbound message proves they own the phone | Official or unofficial | No template needed, and the buyer opens the window. Still needs a platform number and a webhook route |
  | c. Send through the seller's channel the buyer last ordered from | Only inside that seller's 24 h window | Often fails; leaks the platform flow into seller chats. Not recommended |

#### G5. Buyer orders and tracking: **Done** (`app/routers/buyer.py`)

Read-only, across every seller: an order belongs to the buyer when its contact's phone equals the session phone. A buyer can't cancel (Q8 decided); they ask the seller in WhatsApp.

| Method | Path | 2xx | Errors |
|---|---|---|---|
| GET | `/api/buyer/orders?limit=50&offset=0` | `[BuyerOrder]` newest first + `X-Total-Count` | 401 |
| GET | `/api/buyer/orders/{id}` | BuyerOrder + `timeline` | 401; 404 `"Not found"` (not this phone's order) |

"I've paid" has no buyer route: use `pay_token` with the existing `POST /api/pay/{token}/claim` (G6, built), and open the pay screen with `GET /api/pay/{token}`.

```json
// BuyerOrder
{"id": 1, "number": 1, "seller": {"name": "Asha Kurtis", "whatsapp": "+919800000001"},
 "status": "awaiting_payment", "payment_method": "upi", "total_paise": 169800,
 "items": [{"code": "K12", "name": "Blue cotton kurta", "option": "M", "quantity": 2, "unit_price_paise": 84900}],
 "address": "Flat 4B, Lake View, MG Road, Pune 411001", "location": null, "tracking": null,
 "created_at": "2026-12-29T08:40:02Z", "updated_at": "2026-12-29T08:40:02Z",
 "pay_token": "EXAMPLE_TOKEN_1_xxxxxxxxxxxx",
 "timeline": [{"status": "awaiting_payment", "at": "2026-12-29T08:40:02Z"}]}   // timeline on detail only, oldest first
```

| Field | Notes |
|---|---|
| `seller.whatsapp` | The seller's connected number, or `null`. Use for a `wa.me` link |
| `location` | `{lat, lng, name, address}` when the buyer shared a pin, else `null` (same shape as the seller Order) |
| `pay_token` | **Can be `null`**: always for COD, and for UPI orders once the pay link is dead (30 days after delivered/cancelled). Show "Pay now" only when it is set **and** `status` is `awaiting_payment` |
| `timeline` | From a new `order_status_history` table, written on create and on every move. Not from the events outbox, which is pruned after 30 days (`EVENT_RETENTION_DAYS`). Orders that existed before the change get two backfilled entries at most: placed (`created_at`) and current status (`updated_at`) |
| Not exposed | `tenant_id`, `contact_id`, `buyer_name`, `reminded_at` |

If a seller erases the buyer (`DELETE /api/contacts/{id}`), that seller's orders drop out of the buyer's list; other sellers' orders and the buyer's session are unaffected.

#### G6. Public pay JSON (for the SPA Pay screen): **Done** (`app/routers/pay.py`)

JSON next to the HTML page, reusing `upi_intent()` and `segno`. Successful responses send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`; 404 and 409 errors don't. The contract is in §2.8.

| Method | Path | 2xx | Errors |
|---|---|---|---|
| GET | `/api/pay/{token}` (no auth; the 32-byte token is the secret; `Cache-Control: no-store`) | see below | 404 (unknown, short token, or COD) |
| POST | `/api/pay/{token}/claim` | The same pay object, now `status: "payment_claimed"` (`upi_intent`/`qr_svg` null). It's the same move as the buyer replying PAID (`change_status(actor="buyer")`), emits `order.status_changed` with `actor: "buyer"`, and sends no message | 409 `"Cannot move order #N from <status> to payment_claimed"` unless awaiting payment; 404 |

```json
// GET /api/pay/<token> on the seeded stack -> 200 (qr_svg truncated)
{"payee_name": "Asha Textiles", "vpa": "asha@okicici", "seller_name": "Asha Kurtis", "number": 8, "status": "awaiting_payment",
 "total_paise": 59900, "items": [{"name": "Pastel cotton kurti", "option": null, "quantity": 1, "line_total_paise": 59900}],
 "upi_intent": "upi://pay?pa=asha%40okicici&pn=Asha%20Textiles&am=599.00&cu=INR&tn=Order%20%238",
 "qr_svg": "data:image/svg+xml;charset=utf-8,%3Csvg%..."}     // upi_intent and qr_svg are null unless awaiting_payment
```

Get a token from an order's `pay_link` (the last path segment).

Keep sending the existing `/pay/{token}` HTML link in WhatsApp (it works without JS and passed the pilot). Whether `pay_link` should switch to the SPA route is an open question.

#### G7. Demo without a phone: **Done** (`GATEWAY_FAKE=1`)

Without it, seeded channels point at gateway instances that don't exist. So staff replies return `409 {reason: "gateway_error"}` (stored as failed), status changes return `buyer_notified: false`, and `POST /api/channel/refresh` returns 502.

To turn it on, set `GATEWAY_FAKE=1` in `.env`, then run `docker compose up -d app`. **Off by default**, and it replaces any real WhatsApp connection on that stack, so don't use it in production. With it on, `FakeGateway` in `app/gateway.py`:

- sends nothing and returns fake message ids, so replies and notices are stored as `sent`;
- answers `state() = "open"`, so an unofficial connect stays `connecting` until the first `POST /api/channel/refresh`, then becomes `connected`;
- returns a real scannable PNG QR (encoding "OrderPe demo …") for the connect flow;
- accepts any official credentials, with phone `+919800000000`.

Verified end to end with the flag on: QR, refresh to `connected`, official connect, a staff reply (`status: "sent"`) and a status change (`buyer_notified: true`). Limits: unofficial connects in fake mode get no phone number (the real one arrives by gateway webhook), so `order_link` stays null for them. Ticks never move past `sent`. Bot replies to webhook-triggered messages "send" too.

### Tier B: the demo works with client-side workarounds, but the UI needs these

#### G8. Dashboard summary: **Done** (see §2.7a)

The original proposal, kept for reference:

| Method | Path | Auth |
|---|---|---|
| GET | `/api/dashboard` | owner + staff |

```json
{"today": {"orders": 7, "revenue_paise": 512300},
 "awaiting_payment": {"count": 3, "total_paise": 249700},
 "payment_claimed": 1, "to_ship": 4, "pending_handoffs": 2,
 "channel": {"status": "connected", "provider": "unofficial", "phone": "+919800000001"},
 "tz": "Asia/Kolkata"}
```

- "Today" is IST midnight to now.
- `revenue_paise` covers today's orders in `paid`, `shipped`, `delivered`, plus `confirmed` COD (definition open: Q4).
- `to_ship` counts `paid` + `confirmed`.
- `pending_handoffs` counts contacts with `bot_paused_until > now()` whose `paused_reason` is not `takeover` (Q5; a null reason from before 2026-12-30 counts).

#### G9. Total counts for pagination: **Done**

`GET /api/orders` and `GET /api/contacts` send `X-Total-Count` (count of the same filtered query). A header keeps the JSON array shape, so existing clients don't break. Live: `GET /api/orders?limit=2` → `x-total-count: 9`. If the origins ever differ, CORS must expose this header (G2).

#### G10. Paise on orders: **Done**

`order_out()` now returns `total_paise` on Order, and `unit_price_paise` and `line_total_paise` on each item. The rupee strings (`total`, `unit_price`, product `price`) were later **removed** from all JSON responses, `/svc` and the `order.created` event included, so money is paise only. The CSV export still shows rupees.

#### G11. Shop name and channel status for staff: **Done**

Staff get 403 on `/api/tenant/settings` and `/api/channel`, so `GET /api/auth/me` now carries the shop name and channel (§2.2). Original proposal:

```json
{"id": 2, "email": "ravi@example.com", "role": "staff", "tenant_id": 1,
 "tenant": {"name": "Asha Kurtis"}, "channel": {"status": "connected", "phone": "+919800000001"}}
```

#### G12. Chat ergonomics: **Done**

- `GET /api/contacts/{id}/messages?after_id=<int>` returns only newer messages (oldest first), so polling stays cheap and scroll position is kept.
- Contact list items carry `last_message: {id, direction, type, text, created_at} | null`, and every Contact carries `paused_reason: "asked"|"not_understood"|"daily_cap"|"takeover"|null` (column `contacts.bot_paused_reason`, set by every pause). See §2.5 and §3.4.
- `GET /api/contacts?needs_reply=true` is the "Needs reply" tab (bot handoffs only, not staff takeovers: Q5); `X-Total-Count` follows the filter.

#### G13. Order filters: **Done**

On `GET /api/orders` and the CSV: `contact_id`, `q`, `created_from` / `created_to` (IST dates, inclusive). See OrderFilters in §2.7. Note that `q` is a substring match, so `q=neha` also finds "Sneha".

#### G14. Product image upload: **Done** (`app/routers/catalog.py`)

`PUT /api/products/{id}/image` (raw bytes, JPEG/PNG/WebP/AVIF, ≤ 1 MB) and `DELETE /api/products/{id}/image`; plus up to 5 extra photos with `POST /api/products/{id}/images` and `DELETE /api/products/{id}/images/{name}`, listed in the product's `images`; see §2.6.

- The limit is 1 MB, not the 2 MB first proposed: the app-wide body cap (`app/web.py`) and the proxy (`deploy/Caddyfile`) both stop at 1 MB, so the frontend downsizes before upload.
- Files go to the `media` volume (`MEDIA_DIR`, `/srv/media` in the container) and are served at `/media`. The type comes from the file's bytes; the extension follows it.
- Uploaded files are deleted when replaced, cleared, changed by a product `PUT`, or when the product is deleted.
- WhatsApp link previews need `APP_PUBLIC_URL` to be public https, and the proxy must route `/media/*` (G2).
- Uploads are stored as a path (`/media/products/<name>`) and returned as `{APP_PUBLIC_URL}/media/...`, so they keep working when `APP_PUBLIC_URL` changes (a quick tunnel gets a new name on every restart). A form that echoes the URL from an older host is accepted.

### Tier C: correctness and hygiene (found while verifying)

| # | Gap | Evidence | Change |
|---|---|---|---|
| G15 | **Done.** Inputs longer than their DB columns caused a 500 instead of a 422. Now: settings `name` (1–200, trimmed), `payee_name` (1–100, trimmed), `vpa` (≤100), product options (≤100 each), reply `text` (≤4096), staff `email` (≤254). Live recheck: 250-char name → 422 | Exercised: `PATCH /api/tenant/settings {"name": <250 chars>}` returned 500. From column types (not exercised): `OrderLine.option` is `String(100)`, but product options have no length limit, so an order with a >100-char option fails when the bot creates it. `Tenant.name` is 200, `payee_name` 100, `vpa` 100 (the regex allows more). `ReplyIn.text` has no max (svc uses 4096) | `Field(max_length=…)` on `SettingsIn.name` (200), `payee_name` (100), `vpa` (100), each option (100), `ReplyIn.text` (4096). Also reject empty `name` |
| G16 | **Done.** No login throttling; now 10 failures per email and client per 15 min, and 100 per email overall → 429 with `Retry-After` (§1). The client comes from the proxy's `X-Forwarded-For` | `app/routers/auth.py` | Move the counter to the DB or Redis before running several workers |
| G17 | **Done.** `POST /api/auth/password {current_password, new_password}` → 204, revoking other sessions (§2.2). Forgotten password (Q7 decided: no email): the owner resets a staff password with `PUT /api/tenant/staff/{id}/password` (§2.3); a forgotten owner password is reset by the operator with `python -m app.admin reset-password --email …` (password from `ADMIN_OWNER_PASSWORD` or a prompt). Both sign the user out everywhere. The login throttle is in the app's memory, so a locked-out user still waits up to 15 min | `app/routers/tenant.py`, `app/admin.py` | Email or WhatsApp self-service reset only if Q7 is reopened |
| G18 | **Done.** `ban_risk_notice` was only returned when status is `none`; now on every Channel, `null` for official | `channel_out()` | Always include it while `provider != "official"`, or the UI hardcodes the copy |
| G19 | **Done.** No `updated_at` on Order output; now added | The column exists; `order_out()` omits it | Add it to `order_out()` |

---

## 7. Environment

| Thing | Value |
|---|---|
| API base URL (host) | `http://localhost:8100` (container port 8000; `docker-compose.yml`) |
| Interactive docs / OpenAPI | `http://localhost:8100/docs`, `http://localhost:8100/openapi.json` (dev only: turned off when `APP_ENV=production`) |
| Buyer pay page | `{APP_PUBLIC_URL}/pay/{token}` (`.env`, default `http://localhost:8100`) |
| Evolution (WhatsApp gateway) manager | `http://localhost:8180/manager` |
| n8n | `http://localhost:5690` |
| Mailpit (handoff emails) | `http://localhost:8025` |
| Postgres | `localhost:5433` (databases `app`, `app_test`, `evolution`, `n8n`) |
| Frontend dev server (proposed) | Vite on `http://localhost:5173`, proxying `/api`, `/pay` and `/media` to `http://localhost:8100` |

**Start the stack**

```bash
cp .env.example .env              # replace every change-me
docker compose up -d --build      # rebuild after pulling backend changes
./scripts/n8n_import.sh           # first run only: imports and publishes the n8n workflows (the bot runs through n8n)
```

**Demo logins**

- Run `docker compose exec app python scripts/seed_demo.py` (add `--reset` to re-seed). Logins: `owner@asha.demo`, `staff@asha.demo`, `owner@ravi.demo`, all with password `orderpe-demo-1` (or `DEMO_PASSWORD`). Details in G3.
- These are already seeded on the current dev stack.
- Optional: `GATEWAY_FAKE=1` in `.env` so replies and status notices succeed without a phone (G7).
- For buyer screens: `BUYER_DEMO_OTP=000000` in `.env`, then `docker compose up -d app`. Sign in as the demo buyer `+919811110001` with code `000000` (G4). Off by default; without it (and without `BUYER_OTP_INSTANCE`) sign-in answers 503. The limits still apply: after 5 sign-ins in an hour on one phone, use another seeded buyer phone. The demo code refuses (503) a phone that a non-`.demo` seller also has, for example sellers left by an old `smoke_order.py` run. Orders placed before this change show a two-step timeline (placed, current); `seed_demo.py --reset` gives full timelines.
- A real seller: `docker compose exec -e ADMIN_OWNER_PASSWORD='<10+ chars>' app python -m app.admin create-tenant --name "…" --vpa name@bank --owner-email …`

**Trigger a bot conversation without a phone**

The bot runs when n8n receives `message.received` and calls the bot step. So n8n must be up, with its workflows published.

```bash
# 1. the seed script prints each seller's webhook path; or look it up:
docker compose exec -T postgres psql -U app app -c "select id, webhook_secret, tenant_id from channels"

# 2. post a fake inbound WhatsApp message as a buyer. For Asha (COD on) the replies after "Hi, I want K1" are:
#    "2" (size M), "1" (qty), "Priya Sharma", "Flat 4B, MG Road, Pune 411001", "1" (UPI), "1" (confirm). Use a new id each time.
curl -s -X POST http://localhost:8100/webhooks/evolution/<channel_id>/<webhook_secret> \
  -H 'Content-Type: application/json' \
  -d '{"event":"messages.upsert","data":{"key":{"remoteJid":"919811110001@s.whatsapp.net","fromMe":false,"id":"DEMO-1"},"pushName":"Priya","message":{"conversation":"Hi, I want K1"}}}'
```

- The buyer's messages, the bot's replies and the resulting order appear in the Chats and Orders screens.
- Without a real phone, the bot's replies are stored as `failed`, because the gateway can't deliver them, unless `GATEWAY_FAKE=1` (G7).
- `DATABASE_URL=postgresql+psycopg://orderpe:<APP_DB_PASSWORD>@localhost:5433/app uv run python scripts/smoke_order.py` (from the host) plays a full order plus a HELP handoff the same way.

**With a real phone:** connect by QR (WhatsApp connect screen). From another phone, open a product's `order_link` and follow the bot. Pay links need `APP_PUBLIC_URL` to be reachable from the phone (for example through a `cloudflared` tunnel, per the README pilot checklist).

---

## 8. Design brief

*(verbatim)*

> DESIGN BRIEF
> Stack: React 19 + Vite + Tailwind v4 + TanStack Router/Query, built as a PWA.
> Styling, in order of authority:
> 1. Nova design system (@stgai/nova-tokens, @stgai/nova-ui) is the only source of tokens and components. Use its Sidebar, DataTable, Pagination, FilterChips, Stepper, ChatBubbles, Composer, Toaster, SegmentedControl, SkeletonLoader, ThemeProvider/ThemeMode. Use token utilities (bg-card, text-heading, rounded-card), never raw colours, sizes, radii or shadows. Rebrand only through createTheme semantic overrides (brand, primary, ring, chip-*, gradient-action), kept in the product; never edit Nova. Light and dark mode required. Fonts: Montserrat (headings, numbers) and Instrument Sans.
> 2. web-design-toolkit is the process, not a second style system. Use it to choose one intentional visual direction for OrderPe (trust, speed, Indian small-seller context, UPI/WhatsApp), remove generic AI-looking layouts, and review every screen at the end. Add no second component library.
> Responsive: design mobile first (360px) and desktop (1280px). Mobile uses a bottom tab bar, full-width cards instead of tables, bottom sheets for filters and actions, and 44px touch targets. Desktop uses the Nova sidebar and data tables. Buyer screens are mobile-first and lightweight.
> Quality bar: every screen has loading (skeleton), empty, error and success states. Order status uses Nova ok/warn/bad colours plus text, never colour alone. Money in INR, phone numbers readable, accessible focus and contrast.

### Screen specifics

These use only the Nova components named in the brief. Props are not specified here; read them from `@stgai/nova-ui`.

**App shell**

- **Desktop (≥1024 px):** Nova `Sidebar` with Dashboard, Orders, Chats, Products, then WhatsApp, Settings and Staff (owner only), and the shop name + logout at the bottom.
- **Mobile:** a bottom tab bar with four tabs: Home, Orders, Chats, Products. A "More" sheet holds WhatsApp, Settings, Staff and Logout.
- Mount `ThemeProvider` / `ThemeMode` at the root, with a light/dark toggle in Settings and the More sheet. Mount `Toaster` once at the root.

**Formats**

- **Money:** `Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'})`. Show whole rupees without `.00` in lists (`₹1,698`) and full paise on order detail and pay (`₹1,698.00`). Numbers use Montserrat with tabular figures.
- **Phones:** `+91 98111 10001`. Use `tel:` and `https://wa.me/<digits>` links.
- **Times:** IST. Relative time in lists ("2 h ago", using `age_hours`), absolute on detail.

**Seller screens**

| Screen | Details |
|---|---|
| Login | One card, centred. Email, password, submit. Errors inline. No sign-up link (admin-created sellers). "Forgot password?" opens a note, not a form (staff ask the owner; owners contact support) |
| Dashboard | Stat cards: today's orders, revenue, awaiting payment, to verify, to ship, handoffs. Each card links to the filtered Orders list or to Chats. Owner sees a channel banner when not `connected` (warn, links to WhatsApp). Mobile: 2-column card grid |
| Orders list | `FilterChips` for All + the 7 statuses, with "Payment to verify" first (it needs action). Desktop: `DataTable` (#, buyer, items, total, method, status, age) + `Pagination`. Mobile: full-width cards (status chip, #number, buyer, total, age) with "Load more", filters in a bottom sheet. CSV export button (desktop) |
| Order detail | Header: #number, status chip, total. Action buttons come only from `allowed_next`: the primary action is the forward move, Cancel is secondary and destructive with a confirm, and `shipped` opens a tracking input (≤200). Mobile: actions in a sticky bottom bar / bottom sheet. Sections: items, buyer (name, phone, chat link), delivery (address or map link), payment (method, copy pay link) |
| Products | Desktop: `DataTable` (code, name, price, options, sold-out toggle, hidden, copy order link). Mobile: cards. Add/edit in a side panel (desktop) or full-screen sheet (mobile). The form always sends all fields (PUT is a full replace). Price input in ₹. Options as chips. Image: a drop zone / camera picker with preview that downsizes and uploads after save (new products need an id first), Remove, or "Paste a link instead". A gallery under it for the extra photos (add up to 5, remove each), shown from `images`. `SegmentedControl` for All / Visible / Hidden / Sold out (client-side) |
| Chats | List rows: name, last-message preview and time, paused badge with its reason. Tabs All / Needs reply (`needs_reply=true`). Desktop: two panes (list + thread, with the buyer's orders in a right rail at ≥1280 px). Mobile: list → thread. Thread uses `ChatBubbles` (in left, out right, time, ticks, failed state, image/location/"Unsupported message" renderers) and `Composer` at the bottom. Header: name, phone, bot state pill ("Bot active" / "Paused until 14:05") with Take over / Resume. When the 24 h window is closed, the composer is disabled with the §3.7 explanation |
| WhatsApp connect | `Stepper`: 1 Choose (official vs unofficial, with the ban-risk notice and a consent checkbox for unofficial) → 2 Connect (QR at 240 px+ with "Open WhatsApp › Linked devices › Link a device" steps, auto-refreshing; or the 3 credential fields for official) → 3 Connected (number, provider, Disconnect with confirm). `needs_qr` jumps to step 2 with a warn banner |
| Settings | Sections: Shop (name), Payments (UPI ID, payee name, COD toggle), Bot (reminder delay, daily cap), WhatsApp templates (5 rows, official provider only), Appearance (theme). Save per section |
| Staff | List (email, role chip), Add (email, password ≥10), Reset password (dialog: new password + confirm), Remove with confirm. The owner row has neither Reset nor Remove |

**Buyer screens** are lightweight: no sidebar or tab bar, just a single column at ≤480 px and the seller's name as the header.

| Screen | Details |
|---|---|
| Sign in | Phone input with a fixed +91 prefix, then a 6-box OTP with a resend countdown. Copy explains "We'll send a code on WhatsApp" |
| My orders | Cards grouped by seller or flat by date: seller, #number, status chip, total, "Pay now" when awaiting payment |
| Order tracking | `Stepper` placed → paid (or COD confirmed) → shipped → delivered; cancelled shows a bad-tone end state. Timeline times, tracking text, "Message seller" wa.me button |
| Pay | Amount large (Montserrat), payee + VPA, primary "Pay ₹X with UPI app" (`upi://` link; works on mobile), QR for desktop, items, then "I've paid" (secondary). After a claim, show "Waiting for the seller to confirm" (warn) |

---

## 9. Open questions

1. **OTP sender** (G4): **interim decided 2026-12-30**: the operator's own unofficial number (`BUYER_OTP_INSTANCE`). Still open for the long run: a platform official number with an authentication template, reverse OTP, or something else? Who owns the Meta setup? Was: deferred to a later change (`add-buyer-otp-sender`); until then only `BUYER_DEMO_OTP` works.
2. **Pay link target:** **decided 2026-12-30**: keep WhatsApp links on the server page `/pay/{token}` for now; switch only after the frontend pay screen is live. Was: keep WhatsApp links on the server HTML `/pay/{token}`, or switch `pay_link` to the SPA route now that G6 exists? The SPA needs its own path (for example `/b/pay/:token`) so it doesn't collide with the server route behind one origin.
3. **Inbound image `media_url`:** `app/gateway.py` stores Baileys' `imageMessage.url`. (Inferred) That is WhatsApp's encrypted CDN URL, which browsers can't render. No image message exists in the dev DB to confirm. If it can't be rendered, the UI shows "Photo (open on phone)" until the backend downloads and decrypts media through Evolution.
4. **Dashboard definitions:** **decided 2026-12-30**: keep as built (COD counts from `confirmed`). Was: which statuses count as revenue? Built (G8) as `confirmed` COD + `paid` + `shipped` + `delivered`, with "today" from IST midnight. Is COD `confirmed` revenue before delivery?
5. **Pending handoffs vs takeovers:** **decided 2026-12-30**: bot handoffs only. A staff takeover means someone is already on it, so it is left out of `pending_handoffs` and `needs_reply=true`.
6. **Staff powers:** **decided 2026-12-30**: yes, keep it; staff may cancel orders and delete products. Was: staff can cancel orders and delete products today. Is that intended?
7. **Password reset** for sellers: **decided 2026-12-30**: no email. The owner resets staff passwords in the app; the operator resets owner passwords with the admin command (G17).
8. **Buyer scope:** **decided 2026-12-29**: read-only with full detail (items, address, location, tracking) at every seller; no buyer cancel.
9. **Product images for the seed:** which https image host for demo products (the seed shouldn't depend on random external URLs)? Now that uploads exist (G14), the seed could also ship a few small images in the repo and store them like uploads.
10. **Deployment origin:** **decided 2026-12-30**: one domain. The proxy serves the frontend and routes `/api`, `/pay` and `/media` to the app; no CORS (G2). Was: will production serve the SPA and the API on one domain (proxy, no CORS), or separately (G2 CORS option)?
11. **PWA offline:** what should be cached offline (the app shell only is assumed)? Push notifications for new orders or handoffs are not in scope; there is no backend for them.
