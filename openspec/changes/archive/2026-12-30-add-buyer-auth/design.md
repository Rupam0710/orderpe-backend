# Design

## Context

The scope is in `proposal.md` and the behaviour is in `specs/`. The decisions below were made by the user on 2026-12-29:

- Ship with the demo OTP only. The real sender is a later change, behind one function.
- Build a real status history table, not events-as-history.
- Buyers get read-only access with full detail, and can't cancel.

The existing code this change follows:

- **Seller sessions** (`app/security.py`): an opaque `secrets.token_urlsafe(32)`, stored as `sha256`, with sliding expiry, checked by `current_user`.
- **Hourly purge** (`app/events.py` `prune()`).
- **Production refusal list** (`app/config.py` `check_production()`).
- **Pay-link liveness** (`app/routers/pay.py` `upi_order()`).
- **Status writes** happen in exactly two places: `create_order()` and `move()` in `app/orders.py`.

## Decisions

### Separate buyer tables are the separate audience
`buyer_sessions(token_hash pk, phone, last_used_at)`, with a 30-day sliding TTL. `current_buyer` mirrors `current_user` but reads only `buyer_sessions`. A seller token hashes to no buyer row, and the reverse, so the token format can stay the same. Reuse `sha256`, `now` and `secrets.token_urlsafe(32)`.

### OTP rows double as the rate-limit counter
`buyer_otps(id, phone, code_hash, expires_at, attempts, consumed_at, created_at)` has an index on `(phone, created_at)`. The limits:

- **Request:** refused when the last row for the phone is under 30 s old, or there are 5 or more rows in the last hour. The answer is 429 with `Retry-After`. The same 202 comes back whether or not the phone has orders, so phones can't be enumerated.
- **Codes:** 6 digits from `secrets.randbelow`, stored as `sha256(phone + ":" + code)` and compared with `hmac.compare_digest`. Each code lives 5 minutes and is single use. A new request marks older unconsumed codes consumed.
- **Verify:** checks only the newest live code. A wrong code increments `attempts`, and at 5 the code is dead.

Request and verify both take a per-phone Postgres advisory lock (`pg_advisory_xact_lock`) until commit, so parallel calls can't pass the caps. That also covers a phone's first request, which has no row to lock.

No Redis and no in-process memory, so multiple workers agree (unlike seller login's in-process counter).

The worst case is 5 codes × 5 tries = 25 guesses per hour per phone against 10⁶ codes. That's acceptable.

### Demo OTP goes through the same path
When `BUYER_DEMO_OTP` is set, `request` stores a row with that code's hash and `send_otp()` sends nothing. Verify, limits and expiry are therefore exercised exactly as in production. `check_production()` adds `BUYER_DEMO_OTP` to its refusal list. A startup warning isn't enough, because the demo code accepts any phone and would expose every buyer's orders and addresses.

With no demo code and no sender, `request` answers 503 `{"reason": "otp_unavailable"}` before storing anything.

### Phone normalisation
Strip spaces, dashes and brackets. Exactly 10 digits get `+91`. The result must match `^\+\d{8,15}$`, the same E.164 form `jid_to_phone` stores in `contacts.phone`. Anything else is 422 `{field: "phone"}`.

### Cross-seller lookup
```
orders JOIN contacts ON contacts.id = orders.contact_id
WHERE contacts.phone = :session_phone
```
This adds an index on `contacts.phone`, because the existing unique `(tenant_id, phone)` leads with `tenant_id` and can't serve this query.

Order detail is `GET /api/buyer/orders/{id}` on `orders.id` with the same join. Another phone's order returns 404, never 403.

When a seller erases a buyer, the contact's phone becomes `erased-<id>`. That seller's orders drop out of the buyer's view, while other sellers' orders and the buyer's session are unaffected.

### BuyerOrder shape
```json
{"id": 1, "number": 1, "seller": {"name": "Asha Kurtis", "whatsapp": "+919800000001"},
 "status": "awaiting_payment", "payment_method": "upi", "total_paise": 169800,
 "items": [{"code": "K12", "name": "Blue cotton kurta", "option": "M", "quantity": 2, "unit_price_paise": 84900}],
 "address": "…", "location": null, "tracking": null,
 "created_at": "…", "updated_at": "…", "pay_token": "…",
 "timeline": [{"status": "awaiting_payment", "at": "…"}]}
```

- `timeline` appears on the detail response only.
- `seller.whatsapp` is the channel phone, or null.
- `pay_token` is non-null only when `/api/pay/{token}` would answer for it: a UPI order whose link hasn't expired. To get this, extract the liveness check from `upi_order()` into a boolean helper and use it in both places, so the UI never shows a dead "Pay now".
- `contact_id`, `tenant_id`, `buyer_name` and `reminded_at` are never exposed.

### Status history
`order_status_history(id, order_id fk cascade, status, at)` with an index on `(order_id, id)`.

- `create_order()` writes the first row and `move()` writes one row per move, both in the same transaction as the status write.
- **Migration backfill:** each existing order gets its initial status at `created_at`, plus its current status at `updated_at` if they differ. Older history isn't recoverable once events are pruned.
- `seed_demo.py` back-dates the row `create_order()` writes, and adds rows for the moves it applies directly.

## Risks / Trade-offs

- **Demo OTP in a shared demo.** Anyone with the demo URL can read any seeded buyer's orders. This is acceptable for demo data only. Production refusal is the guard.
- **Global order ids** are sequential, so a buyer can infer platform order volume. Accepted for the pilot.
- **No real sender**, so buyer sign-in doesn't work in production until `add-buyer-otp-sender` ships. The 503 tells the UI to say so.
- **The `last_used_at` write** happens on every buyer request, the same as sellers. Fine at pilot scale.
