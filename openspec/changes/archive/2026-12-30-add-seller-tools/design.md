# Design

## Context

Scope is in `proposal.md`, behaviour in `specs/`. Decided by the user on 2026-12-30: owner + admin password reset, one change for G14, G17/Q7 and G12; "needs reply" counts bot handoffs only (Q5); uploads are stored as a path, not an absolute URL.

## Decisions

### Images: raw bytes, 1 MB, type from magic bytes
- Body is the raw file (`Content-Type: image/*`), read as `bytes = Body()`. No multipart, so no `python-multipart`.
- The limit is the existing 1 MB body cap (`app/web.py` `MAX_BODY`, Caddy `max_size 1MB`). Raising it for one path would need exceptions in both places; phones' photos are downsized by the frontend instead. Over the cap → 413 from the middleware.
- The type is sniffed from the first bytes: JPEG `FF D8 FF`, PNG `89 50 4E 47 0D 0A 1A 0A`, WebP `RIFF....WEBP`. Anything else → 415. The extension comes from the sniffed type, never from the header or a filename, and SVG is never accepted, so a stored file can't be served as HTML or script.
- Files go to `{MEDIA_DIR}/products/{uuid4 hex}.{ext}`; `MEDIA_DIR` defaults to `media` (`/srv/media` in the container, a named volume). The Dockerfile creates and chowns it before `USER app`, because the app runs as uid 10001 and a fresh named volume copies the image folder's owner.
- `app.mount("/media", StaticFiles(directory=MEDIA_DIR, check_dir=False))`; the upload creates the folder on first write. Responses keep the `nosniff` header from `Hardening`.
- `image_url` stays the one field the bot and API read. For an upload it holds the path `/media/products/{name}`; `product_out` and the `/svc` product list (`image_link()`) prefix `APP_PUBLIC_URL`, so a new public host (a quick tunnel renames on restart) doesn't break uploads. Seller https links are stored as given.
- The `ProductIn` validator accepts https URLs and any URL whose path is an upload path (http in dev, or an older host the form echoes). `save()` keeps the stored path if it is this product's own, and answers 422 for another product's, so no product can adopt (and later delete) another's file. No data migration: uploads never shipped before this.
- Cleanup: `drop_image(path)` unlinks a file only if the stored value is exactly an upload path (random hex name), so it stays inside `MEDIA_DIR/products`. Called after commit on upload replace, image delete, product delete, and a `PUT` that changes `image_url`. Files are public by unguessable name, as a WhatsApp link preview needs.

### Passwords: owner resets staff, operator resets anyone
- `PUT /api/tenant/staff/{user_id}/password {password}` (owner only, `owned()` so other tenants' ids 404). The target must be staff: an owner target gets 400, so a stolen owner token can't skip the current-password check on `POST /api/auth/password`. Reuses `check_password` (≥ 10) with `max_length=200`. Deletes every session of the target. 204.
- `python -m app.admin reset-password --email X`: password from `ADMIN_OWNER_PASSWORD` or a prompt, never an argument (as `create-tenant`). Deletes the user's sessions. Exit 2 for an unknown email or a short password.
- The login throttle is in the app process's memory; the CLI can't clear it. A locked-out user waits out the 15 minutes. Documented, not fixed.

### Chat list: reason stored next to the pause
- New nullable `contacts.bot_paused_reason String(20)`. `pause(db, contact, until, reason)` sets both; every writer goes through it or sets both:
  - bot handoff (`svc` steps) → the bot's reason: `asked`, `not_understood`, `daily_cap`;
  - `POST /api/contacts/{id}/takeover` → `takeover`;
  - `POST /svc/.../pause` (operator or n8n) → `takeover` (a manual pause, not a bot handoff);
  - resume → null; `erase()` → null; the seed's handed-off contact → `asked`.
- Nothing clears the column when a pause lapses, so `contact_out` returns `paused_reason` only while `bot_paused_until > now()`, exactly like `bot_paused_until`. Existing paused rows have a null reason until their next pause.
- `needs_reply()` is `bot_paused_until > now()` and reason not `takeover` (a null reason counts, so no old handoff is missed). `GET /api/contacts?needs_reply=true|false` and the dashboard's `pending_handoffs` both use it; the filter runs before the `X-Total-Count` count. `false` also keeps rows with no pause at all (SQL `NOT` on a null would drop them).
- `last_message: {id, direction, type, text, created_at} | null` is added on the list only (`contact_out` also feeds `/svc`). One extra query per page: the max message id per listed contact (`ix_messages_contact`), then those rows.
- Q5 decided: staff takeovers are not "needs reply".
