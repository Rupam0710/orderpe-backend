"""Demo data for the seller console and buyer screens. Dev and demo only.

Two sellers (owner + staff logins), products, chats and orders in every status. The demo buyer +919811110001 has
orders with both sellers. Pair it with GATEWAY_FAKE=1 so staff replies and status changes "send" without a phone.

Run:   docker compose exec app python scripts/seed_demo.py [--reset]
Logins use DEMO_PASSWORD (default orderpe-demo-1). --reset deletes only the demo sellers (owner email ends in .demo).
Never connect a real WhatsApp number to a demo seller: the buyer numbers look real, and reminders and notices would go to them.
"""

import argparse
import os
import secrets
import sys
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import delete, select  # noqa: E402
from sqlalchemy.orm import Session as DB  # noqa: E402

from app.bot import HANDOFF_REPLY, step  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Channel, Contact, Event, Message, Order, OrderStatusHistory, Product, Tenant, User  # noqa: E402
from app.orders import TRANSITIONS, Line, create_order  # noqa: E402
from app.routers.svc import order_placed_text  # noqa: E402
from app.routers.webhooks import STOP_REPLY  # noqa: E402
from app.security import now  # noqa: E402
from app.tenancy import check_vpa, create_user  # noqa: E402

M, H, D = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
DEMO_BUYER = "+919811110001"
SEEDED = {"skipped": "seed", "replies": [], "actions": [], "sent": 0}  # marks inbound as handled, so the bot never answers seed messages

# status -> moves after creation, per payment method (each move is checked against TRANSITIONS)
PATHS = {
    "upi": {"awaiting_payment": [], "payment_claimed": ["payment_claimed"], "paid": ["payment_claimed", "paid"],
            "shipped": ["payment_claimed", "paid", "shipped"], "delivered": ["payment_claimed", "paid", "shipped", "delivered"],
            "cancelled": ["cancelled"]},
    "cod": {"confirmed": [], "shipped": ["shipped"], "delivered": ["shipped", "delivered"], "cancelled": ["cancelled"]},
}

ASHA_PRODUCTS = [
    ("K1", "Indigo block-print kurta", 89900, ["S", "M", "L", "XL"], "Hand block-printed cotton, Jaipur."),
    ("K2", "Mustard anarkali kurta", 129900, ["S", "M", "L"], "Flared, with gota trim."),
    ("K3", "White chikankari kurta", 149900, ["M", "L"], "Lucknowi hand embroidery on cotton."),
    ("K4", "Rust linen kurta set", 179900, ["S", "M", "L"], "Kurta with straight pants."),
    ("K5", "Ajrakh silk kurta", 249900, ["M"], "Limited run."),
    ("K6", "Pastel cotton kurti", 59900, [], None),
    ("K7", "Bandhani kurta", 99900, ["S", "M", "L"], "Tie-dye from Kutch."),
    ("D1", "Mulmul dupatta", 34900, [], "Soft cotton mulmul."),
    ("D2", "Phulkari dupatta", 89900, [], "Hand embroidered."),
    ("P1", "Cotton palazzo", 49900, ["S", "M", "L"], None),
    ("P2", "Churidar leggings", 29900, ["Free size"], None),
    ("S1", "Festive kurta set (old stock)", 199900, ["M"], None),
]
RAVI_PRODUCTS = [
    ("G1", "Garam masala 200g", 24900, [], "Stone-ground, small batch."),
    ("T1", "Kashmiri chilli 250g", 19900, [], None),
    ("H1", "Turmeric (Lakadong) 250g", 22900, [], "High curcumin."),
    ("C1", "Cardamom 100g", 39900, ["Green", "Black"], None),
]


def demo_tenant_ids(db: DB) -> list[int]:
    return list(db.scalars(select(User.tenant_id).where(User.role == "owner", User.email.like("%.demo"))))


class Seller:
    """Builds one demo seller inside the caller's transaction."""

    def __init__(self, db: DB, *, name: str, vpa: str, payee: str, cod: bool, phone: str, password: str, emails: list[str], products: list[tuple]):
        self.db = db
        self.t = Tenant(name=name, vpa=check_vpa(vpa), payee_name=payee, cod_allowed=cod, template_map={})
        db.add(self.t)
        db.flush()
        for i, email in enumerate(emails):
            create_user(db, self.t.id, email, password, "owner" if i == 0 else "staff")
        self.channel = Channel(tenant_id=self.t.id, provider="unofficial", instance_name=f"demo-t{self.t.id}-{secrets.token_hex(3)}",
                               webhook_secret=secrets.token_urlsafe(24), status="connected", phone=phone)
        self.queued: list[tuple] = []
        self.products = {code: Product(tenant_id=self.t.id, code=code, name=n, price_paise=p, options=o, description=d) for code, n, p, o, d in products}
        db.add_all([self.channel, *self.products.values()])
        db.flush()

    def contact(self, phone: str, name: str, last_in: timedelta | None, **kw) -> Contact:
        c = Contact(**{"tenant_id": self.t.id, "phone": phone, "name": name, "opt_in": "unknown", "bot_state": {},
                       "last_inbound_at": now() - last_in if last_in is not None else None} | kw)
        self.db.add(c)
        self.db.flush()
        return c

    def msg(self, c: Contact, ago: timedelta, direction: str, text: str | None, *, type: str = "text", status: str | None = None, **kw) -> None:
        self.db.add(Message(tenant_id=self.t.id, contact_id=c.id, direction=direction, type=type, text=text, created_at=now() - ago,
                            status=status or ("received" if direction == "in" else "read"), category=None if direction == "in" else "service",
                            bot_result=SEEDED if direction == "in" else None, **kw))

    def bot_chat(self, c: Contact, texts: list[str], start: timedelta) -> dict:
        """Play texts through the real bot so the thread shows its exact replies. Returns the create_order action."""
        ctx = {"products": [{"code": p.code, "name": p.name, "price_paise": p.price_paise, "options": p.options, "description": p.description,
                             "image_url": p.image_url, "sold_out": p.sold_out} for p in self.products.values() if not p.hidden],
               "cod_allowed": self.t.cod_allowed, "turns_today": 0, "daily_cap": self.t.bot_daily_cap, "awaiting_order": None}
        state, at, action = {}, start, None
        for text in texts:
            self.msg(c, at, "in", text)
            state, replies, actions = step(state, {"type": "text", "text": text, "location": None}, ctx)
            for r in replies:
                self.msg(c, at - 10 * timedelta(seconds=1), "out", r)
            action = next((a for a in actions if a["type"] == "create_order"), action)
            at -= M
        return action

    def order(self, c: Contact, code: str, option: str | None, qty: int, status: str, ago: timedelta, then=None, **kw) -> None:
        """Queue an order. place_orders() creates them oldest first, because the orders list sorts by id.
        then(order) runs once it exists, for messages that quote its number."""
        self.queued.append((ago, (c, code, option, qty, status, ago), kw, then))

    def place_orders(self) -> None:
        for _, args, kw, then in sorted(self.queued, key=lambda q: q[0], reverse=True):
            o = self._place(*args, **kw)
            if then:
                then(o)

    def _place(self, c: Contact, code: str, option: str | None, qty: int, status: str, ago: timedelta, *, method: str = "upi",
               buyer_name: str | None = None, address: str | None = "12 MG Road, Pune 411001", location: dict | None = None,
               tracking: str | None = None, reminded: bool = False) -> Order:
        o = create_order(self.db, self.t, c, [Line(self.products[code], option, qty)], buyer_name=buyer_name or c.name,
                         address=address, location=location, payment_method=method)
        created = now() - ago
        self.db.flush()
        ev = self.db.scalar(select(Event).where(Event.tenant_id == self.t.id, Event.type == "order.created", Event.status == "pending"))
        self._delivered(ev, created)
        # create_order stamped it now. Before the order's fields change: this query autoflushes.
        self.db.scalar(select(OrderStatusHistory).where(OrderStatusHistory.order_id == o.id)).at = created
        # set before the history flushes: a later flush that leaves updated_at alone would let onupdate reset it to now()
        o.created_at = o.updated_at = created
        o.tracking = tracking
        o.reminded_at = created + 6 * H if reminded else None
        moves = PATHS[method][status]
        for i, new in enumerate(moves, 1):  # spread the history between creation and now
            at = created + (ago * 0.8) * i / len(moves)
            actor = "buyer" if new == "payment_claimed" else "staff"
            assert TRANSITIONS[o.status].get(new) == actor, (o.status, new)
            data = {"order_id": o.id, "number": o.number, "from": o.status, "to": new, "tracking": tracking if new == "shipped" else None, "actor": actor}
            ev = Event(tenant_id=self.t.id, type="order.status_changed", payload={}, status="pending", attempts=0)
            ev.payload = {"type": ev.type, "tenant_id": self.t.id, "data": data}
            self.db.add(ev)
            self.db.flush()
            self._delivered(ev, at)
            o.status, o.updated_at = new, at
            self.db.add(OrderStatusHistory(order_id=o.id, status=new, at=at))
        self.db.flush()
        return o

    def _delivered(self, ev: Event, at) -> None:
        # Seed history is already "sent": n8n must never receive it.
        ev.payload = {**ev.payload, "id": ev.id, "occurred_at": at.isoformat()}
        ev.status, ev.delivered_at, ev.created_at, ev.next_attempt_at = "delivered", now(), at, at


def seed(db: DB, password: str) -> list[Seller]:
    asha = Seller(db, name="Asha Kurtis", vpa="asha@okicici", payee="Asha Textiles", cod=True, phone="+919800000001", password=password,
                  emails=["owner@asha.demo", "staff@asha.demo"], products=ASHA_PRODUCTS)
    asha.products["K5"].sold_out = True
    asha.products["S1"].hidden = True

    # Demo buyer: a real bot conversation 20 min ago that ends in an unpaid UPI order, plus an older shipped order.
    priya = asha.contact(DEMO_BUYER, "Priya", 14 * M)
    a = asha.bot_chat(priya, ["Hi, I want K2", "2", "2", "Priya Sharma", "Flat 4B, Lake View, MG Road, Pune 411001", "1", "1"], 20 * M)
    asha.order(priya, a["code"], a["option"], a["quantity"], "awaiting_payment", 14 * M, buyer_name=a["buyer_name"], address=a["address"],
               then=lambda o: asha.msg(priya, 14 * M - timedelta(seconds=5), "out", order_placed_text(o), status="delivered"))
    asha.order(priya, "K7", "M", 1, "shipped", 3 * D, buyer_name="Priya Sharma", address=a["address"], tracking="DTDC D1234567890")

    neha = asha.contact("+919811110005", "Neha Kapoor", 50 * M)
    asha.msg(neha, 50 * M, "in", "Payment done", type="image")
    asha.order(neha, "K1", "L", 1, "payment_claimed", 2 * H, address="B-204, Palm Grove, Andheri West, Mumbai 400053",
               then=lambda o: asha.msg(neha, 50 * M - timedelta(seconds=5), "out", f"Thanks! We'll check the payment for order #{o.number} and confirm shortly."))

    rahul = asha.contact("+919811110002", "Rahul Das", 3 * H)
    asha.msg(rahul, 3 * H, "in", None, type="location", location={"lat": 22.5536, "lng": 88.3520, "name": "Park Street", "address": "Park Street, Kolkata 700016"})
    asha.order(rahul, "D2", None, 1, "confirmed", 3 * H, method="cod", address=None,
               location={"lat": 22.5536, "lng": 88.3520, "name": "Park Street", "address": "Park Street, Kolkata 700016"})

    sneha = asha.contact("+919811110006", "Sneha Iyer", 20 * H)
    asha.order(sneha, "K3", "M", 1, "paid", 1 * D, address="14 Besant Nagar 2nd Ave, Chennai 600090")
    asha.msg(sneha, 20 * H, "in", "When will it ship?")
    asha.msg(sneha, 19 * H, "out", "Tomorrow morning, we'll send tracking.")

    kavya = asha.contact("+919811110007", "Kavya Reddy", 6 * D)
    asha.order(kavya, "K4", "S", 1, "delivered", 6 * D, address="Plot 9, Jubilee Hills, Hyderabad 500033")
    asha.order(kavya, "P1", "M", 2, "delivered", 5 * D, method="cod", address="Plot 9, Jubilee Hills, Hyderabad 500033")
    asha.msg(kavya, 6 * D, "in", "Loved the kurta!")
    asha.msg(kavya, 6 * D - H, "out", "Thank you Kavya! New stock this Friday.", status="failed")

    arjun = asha.contact("+919811110004", "Arjun Mehta", 2 * D)  # reply window closed
    asha.order(arjun, "K6", None, 1, "awaiting_payment", 2 * D, address="7 Residency Road, Bengaluru 560025", reminded=True)
    asha.order(arjun, "D1", None, 2, "cancelled", 5 * D, address="7 Residency Road, Bengaluru 560025")
    asha.msg(arjun, 2 * D, "in", "K6")

    meena = asha.contact("+919811110003", "Meena", 40 * M, bot_paused_until=now() + 24 * H - 40 * M, bot_paused_reason="asked")  # handed off to the seller
    asha.msg(meena, 41 * M, "in", "Do you have K3 in XXL?")
    asha.msg(meena, 40 * M, "in", "help")
    asha.msg(meena, 40 * M - timedelta(seconds=5), "out", HANDOFF_REPLY)

    vikram = asha.contact("+919811110008", "Vikram", 2 * D, opt_in="out", opt_in_at=now() - 2 * D)
    asha.msg(vikram, 2 * D, "in", "STOP")
    asha.msg(vikram, 2 * D - timedelta(seconds=5), "out", STOP_REPLY)

    ravi = Seller(db, name="Ravi Spices", vpa="ravi@okaxis", payee="Ravi Spices", cod=False, phone="+919800000002", password=password,
                  emails=["owner@ravi.demo"], products=RAVI_PRODUCTS)
    rp = ravi.contact(DEMO_BUYER, "Priya", 5 * H)
    ravi.order(rp, "G1", None, 2, "paid", 5 * H, buyer_name="Priya Sharma", address="Flat 4B, Lake View, MG Road, Pune 411001")
    ravi.order(rp, "C1", "Green", 1, "delivered", 10 * D, buyer_name="Priya Sharma", address="Flat 4B, Lake View, MG Road, Pune 411001")
    farhan = ravi.contact("+919811110009", "Farhan", 1 * H)
    ravi.order(farhan, "H1", None, 1, "awaiting_payment", 1 * H, address="22 Civil Lines, Jaipur 302006")
    for s in (asha, ravi):
        s.place_orders()
    return [asha, ravi]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/seed_demo.py")
    parser.add_argument("--reset", action="store_true", help="delete the demo sellers first")
    args = parser.parse_args(argv)
    password = os.environ.get("DEMO_PASSWORD", "orderpe-demo-1")
    with SessionLocal() as db:
        ids = demo_tenant_ids(db)
        if ids and not args.reset:
            print("demo sellers already exist; re-run with --reset to replace them", file=sys.stderr)
            return 2
        if ids:
            db.execute(delete(Tenant).where(Tenant.id.in_(ids)))  # cascades to everything they own
        sellers = seed(db, password)
        db.commit()
        print(f"Seeded. Password for every login: {password}")
        for s in sellers:
            emails = db.scalars(select(User.email).where(User.tenant_id == s.t.id).order_by(User.id)).all()
            print(f"  {s.t.name} (tenant {s.t.id}): {', '.join(emails)}")
            print(f"    bot webhook: /webhooks/evolution/{s.channel.id}/{s.channel.webhook_secret}")
        print(f"  Demo buyer phone (orders with both sellers): {DEMO_BUYER}; buyer sign-in needs BUYER_DEMO_OTP set on the app")
    return 0


if __name__ == "__main__":
    sys.exit(main())
