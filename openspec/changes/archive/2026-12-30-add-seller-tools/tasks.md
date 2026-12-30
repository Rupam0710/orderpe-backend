# Tasks

Backend only. The screens are built in the frontend session from `docs/frontend-handoff.md`.

## 1. Product images (G14)

- [x] 1.1 Add `MEDIA_DIR` to `app/config.py` (default `media`) and to tests' conftest (a temp dir). Mount `/media` in `app/main.py`. Dockerfile: create and chown `/srv/media`; compose: `media` volume; Caddyfile: expose `/media/*`.
- [x] 1.2 In `app/routers/catalog.py` add `PUT /{id}/image` and `DELETE /{id}/image`, magic-byte sniffing, `drop_image()`, store uploads as a path and build the absolute URL on output (`image_link()`, also in `/svc`), and accept an upload URL from any host in the `image_url` validator. Drop files on replace, clear, product update and product delete. Verify with tests: PNG upload served from `/media`; fake bytes → 415; > 1 MB → 413; replace deletes the old file; PUT echoing the URL keeps it; product delete removes the file; foreign id → 404.

## 2. Passwords (G17, Q7)

- [x] 2.1 Add `PUT /api/tenant/staff/{user_id}/password`. Verify: 204 and old staff tokens 401 and new password logs in; owner target 400; staff caller 403; short password 422; foreign id 404.
- [x] 2.2 Add `reset-password --email` to `app/admin.py`. Verify: sessions ended and new password works; unknown email exits 2.

## 3. Chat list (G12)

- [x] 3.1 Add `contacts.bot_paused_reason` and a migration. `pause()` takes a reason; set it from the bot handoff, takeover and `/svc` pause; clear it on resume and `erase()`; the seed's handed-off contact gets `asked`.
- [x] 3.2 `contact_out` returns `paused_reason` while paused. `GET /api/contacts` adds `last_message` and `needs_reply`; the dashboard's `pending_handoffs` uses the same rule (Q5: no takeovers). Verify: takeover → `takeover`; bot handoff → `asked`; lapsed → null; `last_message` newest per contact and null with no messages; `needs_reply=true` excludes takeovers, and its count.

## 4. Docs and checks

- [x] 4.1 Update `docs/frontend-handoff.md` (§2.3, §2.5, §2.6, §3.4, §4, G2 proxy note, G12, G14, G17, Q7, line 8) and the README.
- [x] 4.2 pytest, ruff, `alembic check`, `openspec validate --strict`. Rebuild the stack and upload one image against it (checks the volume permissions).
