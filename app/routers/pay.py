"""Buyer pay page. WhatsApp doesn't make upi:// links tappable, so we send an https link to this page."""

from datetime import timedelta
from html import escape

import segno
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.catalog import rupees
from app.db import get_db
from app.models import Order, OrderLine, Tenant
from app.orders import change_status, upi_intent
from app.security import now

router = APIRouter(tags=["pay"], include_in_schema=False)
FINISHED = {"delivered", "cancelled"}
LINK_AFTER_FINISH = timedelta(days=30)  # buyers can still check status for a while, then the link dies
api_router = APIRouter(prefix="/api/pay", tags=["pay"])
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
# The page needs only its inline <style> and the data: QR image; upi:// is a navigation, which CSP doesn't block.
PAGE_CSP = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}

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


def pay_link_live(order: Order) -> bool:
    return order.payment_method == "upi" and not (order.status in FINISHED and now() - order.updated_at > LINK_AFTER_FINISH)


def upi_order(db: DB, token: str) -> Order:
    """The UPI order behind a pay token, or 404. The token is the only credential, so short ones never match."""
    order = db.scalar(select(Order).where(Order.pay_token == token)) if len(token) >= 32 else None
    if order is None or not pay_link_live(order):
        raise HTTPException(404, "Not found")
    return order


@router.get("/pay/{token}", response_class=HTMLResponse)
def pay_page(token: str, db: DB = Depends(get_db)) -> HTMLResponse:
    order = upi_order(db, token)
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
    return HTMLResponse(html, headers=NO_STORE | PAGE_CSP)


def pay_out(db: DB, order: Order) -> dict:
    tenant = db.get(Tenant, order.tenant_id)
    lines = db.scalars(select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id))
    intent = upi_intent(tenant, order) if order.status == "awaiting_payment" else None
    return {"payee_name": tenant.payee_name, "vpa": tenant.vpa, "seller_name": tenant.name, "number": order.number, "status": order.status,
            "total_paise": order.total_paise,
            "items": [{"name": ln.name, "option": ln.option, "quantity": ln.quantity, "line_total_paise": ln.unit_price_paise * ln.quantity} for ln in lines],
            "upi_intent": intent, "qr_svg": segno.make(intent, error="m").svg_data_uri(scale=5) if intent else None}


@api_router.get("/{token}")
def pay_json(token: str, response: Response, db: DB = Depends(get_db)) -> dict:
    """Public: the pay token is the credential. upi_intent and qr_svg are set only while the order awaits payment."""
    response.headers.update(NO_STORE)
    return pay_out(db, upi_order(db, token))


@api_router.post("/{token}/claim")
def claim(token: str, response: Response, db: DB = Depends(get_db)) -> dict:
    """The buyer says they paid: same move as replying PAID in WhatsApp. 409 unless awaiting payment."""
    response.headers.update(NO_STORE)
    order = upi_order(db, token)
    change_status(db, db.get(Tenant, order.tenant_id), order, "payment_claimed", actor="buyer")
    return pay_out(db, order)
