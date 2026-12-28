# Product build roadmap

Each step is one OpenSpec change (`/opsx:propose` → `/opsx:apply` → `/opsx:archive`). Only change 1 is specced. The rest are sketched here and get their specs once the pilot teaches us something.

## Stack (all self-hosted, open source or source-available)

| Piece | Job | Why this one |
|---|---|---|
| Python app (FastAPI, Postgres) | System of record, rules, order-bot logic, REST API, pay page | User choice. Backend first, API-first |
| Evolution API | WhatsApp gateway, official Cloud API **or** Baileys per tenant | One API for both providers, multi-instance |
| n8n | Every workflow: bot trigger, reminders, broadcasts, connectors | User choice. Holds only our service key (licence) |
| Chatwoot (change 3) | Team inbox | Evolution has a built-in Chatwoot link, so we don't build an inbox |

## Changes in order

| # | Change | Module | Ships |
|---|---|---|---|
| 1 | `add-order-bot-foundation` | Platform + Orders | Tenants, channel (switchable), contacts, n8n bridge, catalog, order bot, UPI pay page, orders API, reminders |
| 2 | `add-seller-dashboard` | Frontend | Seller web UI on the change-1 API (stack chosen then) |
| 3 | `add-shared-inbox` | Support inbox | Chatwoot account per tenant, Evolution→Chatwoot link, bot↔human handoff via Chatwoot status, assignment, canned replies |
| 4 | `add-broadcasts-crm` | Broadcasts & CRM | Tags, segments, opt-in capture, template campaigns, throttled fan-out in n8n, cost estimate from the rate config before send |
| 5 | `add-bookings` | Bookings | Services, staff availability, booking bot flow, reminder 24h/2h before as utility, reschedule/cancel |
| 6 | `add-instagram-bridge` | Acquisition | Instagram comment → private reply with the product's wa.me link (n8n) |
| 7 | `add-signup-and-billing` | SaaS | Self-serve signup, Meta Embedded Signup, ₹499 plan, monthly invoice from the order log |

## Product workflows

**Order (change 1)**
```
Reel / bio wa.me link ("Hi, I want K12")
 → bot: product, price, sizes → size → qty → name → address/pin → summary → UPI or COD
 → order #N created (event → n8n)
 → UPI: pay link (QR + open-UPI button to seller's own VPA) → buyer "PAID" → seller marks paid
 → seller: shipped (+tracking) → delivered; buyer told at each step
 → unpaid after 6h: one utility reminder (n8n cron)
 → "HELP" / confused / too chatty: bot pauses, seller notified, seller replies via the conversation API
```

**Support inbox (change 3):** every chat lands in Chatwoot. The bot handles it until handoff, then the conversation opens for agents, gets assigned, and is answered with canned replies. Resolving it gives the chat back to the bot.

**Broadcast (change 4):** the seller picks a segment (tags, past buyers, opted-in only) and an approved template. The app shows the estimated cost. n8n sends in throttled batches through `/svc/messages`, records delivery and reads, and STOP opts the contact out.

**Booking (change 5):** the buyer sends "book" or uses a wa.me service link. The bot asks for a service, then a day, then a free slot, and confirms. n8n sends reminders at 24h and 2h before. The buyer can reschedule or cancel by reply, and the seller sees a day calendar.

## Rules that hold across all changes

- The app is the trust boundary and holds all tenant secrets. n8n uses one service key.
- No buyer money passes through us. Sellers are billed monthly.
- Sends outside the 24h window go as templates (official) or are refused (unofficial).
- Message rates live in config, because Meta changes them (next change 1 Jan 2027).
