"""Order bot: one pure step per inbound message. No database, no network.

step(state, msg, ctx) -> (new_state, replies, actions)
  state: {} for a fresh conversation, else what the last step returned
  msg:   {"type": "text"|"image"|"location"|..., "text": str|None, "location": dict|None}
  ctx:   {"products": [{"code","name","price_paise","options","description","image_url","sold_out"}],
          "cod_allowed": bool, "turns_today": int, "daily_cap": int, "awaiting_order": int|None}
  actions: {"type": "create_order", ...} | {"type": "claim_payment", "number": n} | {"type": "handoff", "reason": str}
"""

import re

MAX_STRIKES = 3
MENU_SIZE = 10
HELP_WORDS = {"help", "human", "agent", "seller", "talk to seller"}
CANCEL_WORDS = {"cancel", "stop order", "no"}
YES_WORDS = {"1", "yes", "y", "confirm", "ok"}
NO_WORDS = {"2", "no", "n", "cancel"}

HANDOFF_REPLY = "Sure, the seller will reply to you here soon."


def rs(paise: int) -> str:
    return f"₹{paise / 100:,.2f}".replace(".00", "")


def norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def find_code(text: str, products: list[dict]) -> dict | None:
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    return next((p for p in products if p["code"].lower() in words), None)


def menu(products: list[dict], page: int = 0) -> str:
    if not products:
        return "Hi! Our catalogue is being updated. Reply HELP to talk to the seller."
    start_at = page * MENU_SIZE
    rows = "\n".join(f"{p['code']} · {p['name']} · {'SOLD OUT' if p.get('sold_out') else rs(p['price_paise'])}"
                     for p in products[start_at:start_at + MENU_SIZE])
    more = "Reply MORE for more products.\n" if len(products) > start_at + MENU_SIZE else ""
    return f"Hi! Send a product code to order:\n{rows}\n\n{more}Reply HELP to talk to the seller."


def numbered(options: list[str]) -> str:
    return "\n".join(f"{i}. {o}" for i, o in enumerate(options, 1))


def pick(text: str, options: list[str]) -> str | None:
    t = norm(text)
    if t.isdigit() and 1 <= int(t) <= len(options):
        return options[int(t) - 1]
    return next((o for o in options if norm(o) == t), None)


def question(state: dict, ctx: dict) -> str:
    """The prompt for the current stage (also used to repeat it after a bad answer)."""
    p = state["product"]
    stage = state["stage"]
    if stage == "option":
        return f"Which option?\n{numbered(p['options'])}\n\nReply with the number."
    if stage == "qty":
        return "How many would you like? (1-20)"
    if stage == "name":
        return "What name should we put on the order?"
    if stage == "address":
        return "Please send your full delivery address with pincode, or share your location pin."
    if stage == "payment":
        return "How would you like to pay?\n1. UPI (pay now)\n2. Cash on delivery"
    if stage == "confirm":
        total = p["price_paise"] * state["qty"]
        option = f" ({state['option']})" if state.get("option") else ""
        where = state.get("address") or "Shared location pin"
        pay = "Cash on delivery" if state.get("payment") == "cod" else "UPI"
        return (f"Please confirm your order:\n{p['name']}{option} × {state['qty']} = {rs(total)}\n"
                f"Name: {state['name']}\nAddress: {where}\nPayment: {pay}\n\nReply 1 to confirm or 2 to cancel.")
    raise ValueError(stage)


def quote(product: dict) -> str:
    lines = [f"{product['name']} · {rs(product['price_paise'])}"]
    if product.get("description"):
        lines.append(product["description"])
    if product.get("image_url"):
        lines.append(product["image_url"])  # WhatsApp shows a preview of the link
    return "\n".join(lines)


def snapshot(product: dict) -> dict:
    return {k: product.get(k) for k in ("code", "name", "price_paise", "options")}


def start(product: dict) -> dict:
    return {"stage": "option" if product.get("options") else "qty", "product": snapshot(product), "strikes": 0}


def changed(state: dict, products: list[dict]) -> dict | None:
    """The state updated to the live product if its price or the chosen option changed mid-chat, else None.
    A product that vanished or sold out is left to the order step, which refuses it."""
    live = next((p for p in products if p["code"] == state["product"]["code"]), None)
    if live is None:
        return None
    option, options = state.get("option"), live.get("options") or []
    option_gone = option is not None and option not in options
    if live["price_paise"] == state["product"]["price_paise"] and not option_gone and bool(options) == bool(state["product"].get("options")):
        return None
    new = dict(state) | {"product": snapshot(live), "strikes": 0}
    if options and (option_gone or option is None):
        new |= {"stage": "option", "option": None}
    elif not options:
        new["option"] = None
    return new


def handoff(reason: str) -> tuple[dict, list[str], list[dict]]:
    return {}, [HANDOFF_REPLY], [{"type": "handoff", "reason": reason}]


def step(state: dict, msg: dict, ctx: dict) -> tuple[dict, list[str], list[dict]]:
    text = norm(msg.get("text"))
    products = ctx["products"]

    if ctx["turns_today"] >= ctx["daily_cap"]:
        return handoff("daily_cap")
    if text in HELP_WORDS:
        return handoff("asked")
    if ctx.get("awaiting_order") and (text in {"paid", "done", "payment done"} or msg.get("type") == "image") and not state.get("stage"):
        n = ctx["awaiting_order"]
        return {}, [f"Thanks! We'll check the payment for order #{n} and confirm shortly."], [{"type": "claim_payment", "number": n}]

    stage = state.get("stage")
    if stage is None and text == "more" and products:
        # page = the one last shown; a fresh chat starts at 0, and past the last page we wrap round
        page = state["page"] + 1 if "page" in state else 0
        if page * MENU_SIZE >= len(products):
            page = 0
        return {"strikes": state.get("strikes", 0), "page": page}, [menu(products, page)], []
    if stage is None:
        product = find_code(text, products)
        if product is None:
            strikes = state.get("strikes", 0) + 1
            if strikes >= MAX_STRIKES:
                return handoff("not_understood")
            return {"strikes": strikes, "page": 0}, [menu(products)], []
        if product.get("sold_out"):
            return state, [f"Sorry, {product['name']} is sold out. Send another code, or reply MORE to see the menu."], []
        new = start(product)
        return new, [quote(product), question(new, ctx)], []

    if text in CANCEL_WORDS and stage != "confirm":
        return {}, ["Okay, cancelled. Send a product code anytime to order."], []

    new = dict(state)
    ok = False
    if stage == "option":
        choice = pick(text, state["product"]["options"])
        if choice:
            new |= {"option": choice, "stage": "qty"}
            ok = True
    elif stage == "qty":
        if text.isdigit() and 1 <= int(text) <= 20:
            new |= {"qty": int(text), "stage": "name"}
            ok = True
    elif stage == "name":
        raw = " ".join((msg.get("text") or "").split())
        if msg.get("type") == "text" and 1 <= len(raw) <= 100:
            new |= {"name": raw, "stage": "address"}
            ok = True
    elif stage == "address":
        raw = (msg.get("text") or "").strip()
        nxt = "payment" if ctx["cod_allowed"] else "confirm"
        if msg.get("type") == "location" and msg.get("location"):
            new |= {"location": msg["location"], "address": None, "stage": nxt, "payment": None if ctx["cod_allowed"] else "upi"}
            ok = True
        elif msg.get("type") == "text" and len(raw) >= 10:
            new |= {"address": raw, "stage": nxt, "payment": None if ctx["cod_allowed"] else "upi"}
            ok = True
    elif stage == "payment":
        choice = {"1": "upi", "upi": "upi", "2": "cod", "cod": "cod", "cash": "cod", "cash on delivery": "cod"}.get(text)
        if choice:
            new |= {"payment": choice, "stage": "confirm"}
            ok = True
    elif stage == "confirm":
        if text in YES_WORDS:
            if fresh := changed(state, products):
                return fresh, [f"Sorry, {fresh['product']['name']} changed while we were chatting.", question(fresh, ctx)], []
            p = state["product"]
            action = {"type": "create_order", "code": p["code"], "option": state.get("option"), "quantity": state["qty"],
                      "buyer_name": state["name"], "address": state.get("address"), "location": state.get("location"),
                      "payment_method": state.get("payment") or "upi"}
            return {}, [], [action]
        if text in NO_WORDS:
            return {}, ["Okay, cancelled. Send a product code anytime to order."], []

    if ok:
        new["strikes"] = 0
        return new, [question(new, ctx)], []
    new["strikes"] = state.get("strikes", 0) + 1
    if new["strikes"] >= MAX_STRIKES:
        return handoff("not_understood")
    return new, [question(new, ctx)], []
