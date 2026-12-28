# Proposal

## Why

Instagram/Reels sellers lose orders in DM chaos ("price?", "link?"). The concierge plan in `plans/whatsapp-business-app/001_creator-gtm/` routes buyers to WhatsApp with a `wa.me` link. This change builds the smallest product that automates that path end to end: buyer opens WhatsApp, gets the product, gives an address, gets a UPI pay link, and the seller sees a clean order log. It also lays the multi-tenant platform that the inbox, broadcast and booking modules will reuse.

## What Changes

- Multi-tenant platform: tenants (one per seller business), staff users with login, strict per-tenant data isolation. Tenants are created by a platform admin (no self-serve signup yet).
- WhatsApp channel per tenant through a self-hosted gateway, switchable between the official Cloud API and the unofficial WhatsApp Web (Baileys) connection. Inbound messages are stored once; outbound goes through one send API that enforces the 24h window and template rules.
- Contacts created automatically from inbound chats, with opt-in state.
- Workflow bridge: every business event (message received, order created, status changed, handoff requested) is delivered to n8n with retries. n8n calls back into the app with one service key. n8n triggers the bot and runs reminders and connectors. The bot's step logic runs in the app, where it can be tested.
- Catalog: products with a short code, price and simple variants, managed through the API.
- Orders: WhatsApp order bot (logic in the app, triggered by n8n) that captures product, variant, quantity and address. It creates the order, then sends an https pay link that opens the seller's own UPI app intent and shows a QR. The seller confirms payment and moves the order through its statuses, and the buyer is told about each change. Unpaid orders get a reminder.
- Conversation API (thread, staff reply, take over / resume bot) so a seller on Cloud API can take over when the bot hands off.
- API-first backend: every seller action is an endpoint. Until the seller dashboard exists, staff use the generated API docs during the pilot.

## Out of scope (later changes)

| Not in this change | Picked up by |
|---|---|
| Seller dashboard UI (web frontend on top of this API) | `add-seller-dashboard` |
| Shared team inbox, assignment, canned replies (Chatwoot) | `add-shared-inbox` |
| Segments, campaigns, template broadcasts, opt-in capture flows | `add-broadcasts-crm` |
| Services, slots, booking bot, appointment reminders | `add-bookings` |
| Instagram comment-to-DM trigger | `add-instagram-bridge` |
| Self-serve signup, Meta Embedded Signup, monthly seller invoicing | `add-signup-and-billing` |
| Inventory, udhaar/credit, payment gateways, holding buyer money | Not planned (see research.md) |

## Capabilities

### New Capabilities

- `tenancy`: tenants, staff users, login, and per-tenant data isolation.
- `whatsapp-channel`: connecting a tenant's WhatsApp number with either provider, receiving messages, and sending under window and template rules.
- `contacts`: buyer records created from chats, with opt-in and bot-pause state.
- `workflow-bridge`: event delivery to n8n and the service API n8n uses to act on the app.
- `catalog`: products and variants a tenant sells.
- `orders`: order capture over WhatsApp, UPI pay link, order lifecycle, buyer notifications and unpaid reminders.

### Modified Capabilities

None (first change).

## Impact

- New Python service (FastAPI, Postgres), API-first. The only HTML it serves is the buyer pay page.
- New self-hosted dependencies in Docker Compose: Postgres, Evolution API (WhatsApp gateway), n8n.
- n8n workflows are checked into the repo as JSON exports.
- External: Meta Cloud API credentials per tenant (entered by us during onboarding) or a QR-linked phone for the unofficial mode.
