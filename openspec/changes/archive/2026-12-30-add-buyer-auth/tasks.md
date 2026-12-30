# Tasks

Backend only. The buyer screens are built in the separate frontend session from `docs/frontend-handoff.md`.

## 1. Status history

- [x] 1.1 Add the `OrderStatusHistory` model and a migration. The migration also adds the index on `contacts.phone` and backfills each existing order with its initial status at `created_at` (`confirmed` for COD, else `awaiting_payment`), plus its current status at `updated_at` if that differs. Write a row in `create_order()` and in `move()`. Verify with a test that create → claim → paid → shipped leaves four rows in order, and that `prune()` leaves them alone.
- [x] 1.2 Update `scripts/seed_demo.py` `_place()`, which calls `create_order()` (it writes the first row, stamped now) and then sets each status directly. Back-date that first row to `created`, and add one row per move at its `at`. Verify with `tests/test_seed.py`: every seeded order has history ending in its current status.

## 2. Buyer auth

- [x] 2.1 Add the `BuyerOtp` and `BuyerSession` models and a migration. In `app/security.py`, add `new_buyer_session`, `current_buyer` (30-day sliding) and `purge_buyer` (idle sessions; OTP rows older than a day), and call it from `prune()`. Add `BUYER_DEMO_OTP` to `app/config.py` and to the `check_production()` refusal list. Verify with a test that production refuses to start with the demo code set.
- [x] 2.2 Add `app/routers/buyer.py` with `otp/request`, `otp/verify` and `logout`, phone normalisation, the DB-counted limits, and `send_otp()` (demo code only; 503 otp_unavailable otherwise). Wire it in `app/main.py`. Verify with tests for:
  - phone normalisation and 422;
  - same 202 for known and unknown phones;
  - 429 at 30 s and at 5 per hour;
  - expiry, single use, and death after 5 wrong tries;
  - a new request killing the old code;
  - 503 without a sender;
  - a seller token getting 401 on buyer routes, and the reverse.

## 3. Buyer orders

- [x] 3.1 Extract the pay-link liveness check from `upi_order()` into a boolean helper. Add `GET /api/buyer/orders` (limit/offset, `X-Total-Count`, newest first) and `GET /api/buyer/orders/{id}` (plus `timeline`). Verify with tests for:
  - the demo buyer seeing both sellers' orders;
  - 404 on another phone's order;
  - `pay_token` null for COD and for expired links;
  - no `contact_id`/`tenant_id` in the response;
  - erased contacts dropping out.

## 4. Docs and check

- [x] 4.1 Update `docs/frontend-handoff.md`:
  - mark G4/G5 **Done** with the built shapes;
  - drop `GET /api/buyer/me`, `claim-payment` and the per-IP limit;
  - replace the events-as-history shortcut with the history table;
  - in §9, record Q8 (read-only, full detail, no cancel) and that Q1 stays open;
  - add `BUYER_DEMO_OTP` to §7.

  Verify that every `/api/buyer` route in `app.openapi()` is documented.
- [x] 4.2 Run `uv run pytest` and the linter, rebuild the stack (`docker compose up -d --build app`; the migration backfills existing orders), and sign in as `+919811110001` with the demo code against the running app. Verify both sellers' orders and a timeline come back. Re-seeding (`seed_demo.py --reset`) for full timelines is left to the user.
