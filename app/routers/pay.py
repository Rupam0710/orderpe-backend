"""Buyer pay page. WhatsApp doesn't make upi:// links tappable, so we send an https link to this page."""

from html import escape

import segno
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.catalog import rupees
from app.db import get_db
from app.models import Order, OrderLine, Tenant
from app.orders import upi_intent

router = APIRouter(tags=["pay"], include_in_schema=False)

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Pay {payee} · Order #{number}</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:420px;margin:0 auto;padding:24px;color:#111;line-height:1.4}}
h1{{font-size:1.25rem;margin:0 0 4px}} .muted{{color:#555}} .amount{{font-size:2rem;font-weight:700;margin:16px 0}}
.btn{{display:block;text-align:center;background:#0a7d32;color:#fff;padding:14px;border-radius:8px;text-decoration:none;font-weight:600;font-size:1.05rem}}
.qr{{display:block;margin:20px auto;width:240px;height:240px}} table{{width:100%;border-collapse:collapse;margin-top:16px}}
td{{padding:4px 0;border-bottom:1px solid #eee}} td:last-child{{text-align:right}} .note{{font-size:.9rem;margin-top:16px}}
</style></head><body>
<h1>{payee}</h1><div class="muted">Order #{number}</div>
<div class="amount">₹{amount}</div>
{body}
<table>{lines}</table>
<p class="note muted">You pay {payee} directly via UPI ({vpa}). After paying, reply <b>PAID</b> in WhatsApp.</p>
</body></html>"""


@router.get("/pay/{token}", response_class=HTMLResponse)
def pay_page(token: str, db: DB = Depends(get_db)) -> HTMLResponse:
    order = db.scalar(select(Order).where(Order.pay_token == token)) if len(token) >= 32 else None
    if order is None or order.payment_method != "upi":
        raise HTTPException(404, "Not found")
    tenant = db.get(Tenant, order.tenant_id)
    if order.status == "awaiting_payment":
        intent = upi_intent(tenant, order)
        qr = segno.make(intent, error="m").svg_data_uri(scale=5)
        body = f'<a class="btn" href="{escape(intent)}">Pay ₹{rupees(order.total_paise)} with a UPI app</a><img class="qr" alt="UPI QR code" src="{qr}"><div class="muted" style="text-align:center">On a computer? Scan this with any UPI app.</div>'
    else:
        body = f'<p><b>Status: {escape(order.status.replace("_", " "))}</b>. No payment needed here.</p>'
    lines = "".join(f"<tr><td>{escape(ln.name)}{' (' + escape(ln.option) + ')' if ln.option else ''} × {ln.quantity}</td><td>₹{rupees(ln.unit_price_paise * ln.quantity)}</td></tr>"
                    for ln in db.scalars(select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)))
    html = PAGE.format(payee=escape(tenant.payee_name), number=order.number, amount=rupees(order.total_paise), body=body, lines=lines, vpa=escape(tenant.vpa))
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
