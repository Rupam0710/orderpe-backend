# Proposal

## Why

The frontend handoff (`docs/frontend-handoff.md` §6) still has three seller gaps that the UI works around:

- **G14:** sellers must paste an https image link; there is no upload.
- **G17 / Q7:** a seller who forgets their password has no way back in. Only a signed-in user can change their own password.
- **G12 (deferred part):** the chat list can't show a last-message preview, can't tell a bot handoff from a staff takeover, and has no "needs reply" filter.

## What Changes

- **Product image upload (G14).** `PUT /api/products/{id}/image` takes raw JPEG, PNG or WebP bytes (≤ 1 MB, the existing body cap), stores them in a media folder, and sets `image_url` to `{APP_PUBLIC_URL}/media/products/{uuid}.{ext}`. `DELETE /api/products/{id}/image` clears it. The app serves `/media`. Files the app stored are deleted when replaced, cleared or when the product is deleted.
- **Password reset without email (G17, Q7 decided: owner + admin).** The owner sets a new password for a staff member (`PUT /api/tenant/staff/{id}/password`), which signs that staff member out everywhere. A forgotten owner password is reset by the platform operator with `python -m app.admin reset-password --email …`. No email or SMTP is added.
- **Chat list (G12).** Contacts carry `paused_reason` (`asked`, `not_understood`, `daily_cap`, `takeover`, or null). `GET /api/contacts` adds `last_message` per item and a `needs_reply` filter. "Needs reply" means a bot handoff still paused; staff takeovers are left out of it and of the dashboard's `pending_handoffs` (Q5 decided 2026-12-30).
- The handoff doc, README, compose, Caddyfile, Dockerfile and seed are updated to match.

## Out of scope

| Not in this change | Why |
|---|---|
| Password reset by email or WhatsApp code | Decided 2026-12-30: owner + admin reset is enough; no mail sender exists |
| Images over 1 MB, resizing or thumbnails on the server | The frontend downsizes before upload (canvas to JPEG/WebP) |
| Seed demo product images | Handoff Q9 is still open |
| Buyer password reset | Buyers have no password; they sign in with a WhatsApp code |

## Capabilities

### New Capabilities

- `product-images`: upload, replace and clear a product image.
- `seller-passwords`: owner resets staff passwords; operator resets any seller password.
- `chat-list`: pause reason, last message and paused filter on the contact list.

### Modified Capabilities

None (no main specs exist yet).

## Impact

- New migration: `contacts.bot_paused_reason`.
- New env var `MEDIA_DIR` (default `media`, so `/srv/media` in the image) and a `media` volume.
- `deploy/Caddyfile` must expose `/media/*`.
