# Proposal

## Why

Buyers can pay today (`/pay/{token}` and `/api/pay/{token}`), but they can't see their orders. The frontend handoff (`docs/frontend-handoff.md` §6 G4–G5) has three buyer screens blocked on the backend: sign in, My orders, and order tracking. Buyers have no identity today; they are per-seller `contacts` rows keyed by phone. This change gives a buyer a phone-proven session and read-only access to their orders across every seller.

## What Changes

- **Buyer sign-in by OTP.** The buyer enters a phone number and gets a 6-digit code. Verifying the code returns an opaque buyer token. Buyer tokens live in their own tables, so a buyer token never passes seller auth and a seller token never passes buyer auth.
- **No real sender yet.** The OTP is sent through one function, `send_otp()`. In this change it only supports `BUYER_DEMO_OTP` (a fixed dev code, and nothing is sent). With no demo code set, requests answer 503 `otp_unavailable`. Production refuses to start with `BUYER_DEMO_OTP` set.
- **My orders and order detail.** These are read-only and span every seller. They are matched by `contacts.phone` equal to the session phone. They show full detail: items, total, status, tracking, address, seller name and WhatsApp number, and a pay token while the pay link is live.
- **Order status history.** A new `order_status_history` table is written wherever an order's status is set. It feeds the tracking timeline, and it survives the 30-day outbox prune (`EVENT_RETENTION_DAYS`), which the handoff's proposed events-as-history shortcut does not.
- Housekeeping, the demo seed and the handoff doc are updated to match.

## Out of scope (later changes)

| Not in this change | Picked up by |
|---|---|
| A real OTP sender (platform official number with a Meta authentication template, or reverse OTP); a global send cap that goes with it | `add-buyer-otp-sender` (handoff Q1) |
| Buyer cancelling an unpaid order (no `actor=buyer` cancel transition exists) | Not planned; the buyer asks the seller in WhatsApp |
| A `claim-payment` route under `/api/buyer` | Not needed: the UI uses `pay_token` with the existing `POST /api/pay/{token}/claim` |
| `GET /api/buyer/me` | Not needed: the phone comes back from verify, and any 401 sends the buyer to sign in |
| Per-IP OTP limits | Not planned: behind a proxy every client shares one IP (same reasoning as seller login in `app/routers/auth.py`) |
| Buyer push notifications | Not planned |
| Switching WhatsApp pay links to the SPA route | Handoff Q2, separate decision |

## Capabilities

### New Capabilities

- `buyer-access`: buyer OTP sign-in, buyer sessions, and the buyer's read-only order list and detail across sellers.

### Modified Capabilities

- `orders`: every status an order takes is recorded with its time.
