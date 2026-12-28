#!/bin/sh
# Import (or re-import) the dev SMTP credential and all workflows, then publish them.
# Workflow and credential ids are fixed in the JSON, so re-running updates in place.
set -e
docker compose exec -T n8n sh -c '
  n8n import:credentials --input=/n8n-import/credentials/smtp-dev.json
  for f in /n8n-import/workflows/*.json; do n8n import:workflow --input="$f"; done
  n8n publish:workflow --id=appEventsRouter1
  n8n publish:workflow --id=paymentReminder1
'
docker compose restart n8n
