from app.bot import HANDOFF_REPLY, step

K12 = {"code": "K12", "name": "Blue kurta", "price_paise": 79900, "options": ["S", "M", "L"], "description": None, "image_url": None}
MUG = {"code": "MUG1", "name": "Mug", "price_paise": 29900, "options": [], "description": None, "image_url": "https://cdn/mug.jpg"}


def ctx(**kw):
    return {"products": [K12, MUG], "cod_allowed": False, "turns_today": 0, "daily_cap": 20, "awaiting_order": None} | kw


def say(state, text, **kw):
    return step(state, {"type": "text", "text": text, "location": None}, ctx(**kw))


def run(*texts, **kw):
    state, replies, actions = {}, [], []
    for t in texts:
        state, replies, actions = say(state, t, **kw)
    return state, replies, actions


def test_code_in_prefilled_text_quotes_product_with_options():
    state, replies, _ = say({}, "Hi, I want K12")
    assert "Blue kurta · ₹799" in replies[0]
    assert "1. S\n2. M\n3. L" in replies[1] and state["stage"] == "option"


def test_code_match_is_case_insensitive_and_whole_word():
    assert say({}, "k12 please")[0]["stage"] == "option"
    assert say({}, "K123")[0].get("stage") is None


def test_product_without_options_skips_to_quantity_and_shows_image_link():
    state, replies, _ = say({}, "MUG1")
    assert state["stage"] == "qty" and "https://cdn/mug.jpg" in replies[0]


def test_unknown_text_gets_menu():
    state, replies, actions = say({}, "hello")
    assert "K12 · Blue kurta · ₹799" in replies[0] and "HELP" in replies[0] and actions == []


def test_full_upi_order():
    state, replies, actions = run("K12", "2", "2", "Priya Sharma", "12 MG Road, Pune 411001")
    assert state["stage"] == "confirm"
    assert "Blue kurta (M) × 2 = ₹1,598" in replies[0] and "Payment: UPI" in replies[0]
    state, replies, actions = say(state, "1")
    assert state == {} and actions == [{"type": "create_order", "code": "K12", "option": "M", "quantity": 2, "buyer_name": "Priya Sharma",
                                        "address": "12 MG Road, Pune 411001", "location": None, "payment_method": "upi"}]


def test_option_by_name_and_location_pin():
    state, *_ = run("K12", "m", "1", "Priya")
    state, replies, _ = step(state, {"type": "location", "text": None, "location": {"lat": 18.5, "lng": 73.8}}, ctx())
    assert state["stage"] == "confirm" and state["location"] == {"lat": 18.5, "lng": 73.8} and "location pin" in replies[0]


def test_cod_asks_payment_method():
    state, replies, _ = run("MUG1", "1", "Ravi", "Flat 4, Andheri East, Mumbai 400069", cod_allowed=True)
    assert state["stage"] == "payment"
    state, replies, _ = say(state, "2", cod_allowed=True)
    assert "Cash on delivery" in replies[0]
    _, _, actions = say(state, "yes", cod_allowed=True)
    assert actions[0]["payment_method"] == "cod"


def test_invalid_answer_repeats_question():
    state, *_ = run("K12")
    state, replies, _ = say(state, "7")
    assert state["stage"] == "option" and "1. S" in replies[0] and state["strikes"] == 1


def test_quantity_bounds():
    state, *_ = run("MUG1")
    assert say(state, "0")[0]["stage"] == "qty"
    assert say(state, "21")[0]["stage"] == "qty"
    assert say(state, "20")[0]["stage"] == "name"


def test_short_address_rejected():
    state, *_ = run("MUG1", "1", "Ravi")
    assert say(state, "Pune")[0]["stage"] == "address"


def test_cancel_at_summary_creates_nothing():
    state, *_ = run("MUG1", "1", "Ravi", "Flat 4, Andheri East, Mumbai 400069")
    state, replies, actions = say(state, "cancel")
    assert state == {} and actions == [] and "cancelled" in replies[0]


def test_cancel_mid_flow():
    state, *_ = run("K12", "1")
    state, replies, actions = say(state, "cancel")
    assert state == {} and actions == []


def test_help_hands_off():
    state, replies, actions = say({"stage": "qty", "product": K12}, "HELP")
    assert replies == [HANDOFF_REPLY] and actions == [{"type": "handoff", "reason": "asked"}] and state == {}


def test_three_unrecognised_replies_in_a_row_hand_off():
    state, *_ = run("K12")
    state, *_ = say(state, "x")
    state, *_ = say(state, "y")
    _, replies, actions = say(state, "z")
    assert actions == [{"type": "handoff", "reason": "not_understood"}]


def test_three_unknown_messages_with_no_conversation_hand_off():
    _, _, actions = run("hi", "hello", "??")
    assert actions[0]["reason"] == "not_understood"


def test_daily_cap_hands_off():
    _, replies, actions = say({}, "K12", turns_today=20)
    assert actions == [{"type": "handoff", "reason": "daily_cap"}]


def test_paid_claims_awaiting_order():
    state, replies, actions = say({}, "Paid", awaiting_order=7)
    assert actions == [{"type": "claim_payment", "number": 7}] and "#7" in replies[0]


def test_screenshot_claims_payment():
    _, _, actions = step({}, {"type": "image", "text": None, "location": None}, ctx(awaiting_order=3))
    assert actions == [{"type": "claim_payment", "number": 3}]


def test_paid_without_awaiting_order_is_just_unknown():
    _, replies, actions = say({}, "paid")
    assert actions == [] and "Send a product code" in replies[0]


def many(n):
    return [{**MUG, "code": f"P{i}", "name": f"Item {i}"} for i in range(1, n + 1)]


def test_more_pages_through_the_menu_and_wraps():
    prods = many(25)
    state, replies, _ = say({}, "hi", products=prods)
    assert "P10 ·" in replies[0] and "P11" not in replies[0] and "Reply MORE" in replies[0]
    state, replies, _ = say(state, "More", products=prods)
    assert "P11 ·" in replies[0] and "P20 ·" in replies[0] and "Reply MORE" in replies[0]
    state, replies, _ = say(state, "more", products=prods)
    assert "P21 ·" in replies[0] and "P25 ·" in replies[0] and "Reply MORE" not in replies[0]
    state, replies, _ = say(state, "more", products=prods)
    assert "P1 ·" in replies[0]  # wrapped to the first page


def test_more_on_a_fresh_chat_shows_first_page_and_is_not_a_strike():
    state, replies, _ = say({}, "more", products=many(25))
    assert "P1 ·" in replies[0] and state["strikes"] == 0
    assert "Reply MORE" not in say({}, "hi", products=many(10))[1][0]


def test_sold_out_product_is_listed_but_not_orderable():
    prods = [K12 | {"sold_out": True}, MUG]
    assert "K12 · Blue kurta · SOLD OUT" in say({}, "hi", products=prods)[1][0]
    state, replies, actions = say({}, "K12", products=prods)
    assert "sold out" in replies[0] and "stage" not in state and not actions
    assert say({}, "MUG1", products=prods)[0]["stage"] == "qty"


def test_price_change_mid_chat_asks_again_at_the_new_price():
    state, replies, _ = run("K12", "2", "1", "Priya", "12 MG Road, Pune 411001")
    assert state["stage"] == "confirm" and "₹799" in replies[0]
    dearer = K12 | {"price_paise": 99900}
    state, replies, actions = step(state, {"type": "text", "text": "1", "location": None}, ctx(products=[dearer, MUG]))
    assert actions == [] and state["stage"] == "confirm" and "changed" in replies[0] and "₹999" in replies[1]
    state, _, actions = step(state, {"type": "text", "text": "1", "location": None}, ctx(products=[dearer, MUG]))
    assert actions[0]["type"] == "create_order"


def test_removed_option_mid_chat_asks_for_the_option_again():
    state, _, _ = run("K12", "3", "1", "Priya", "12 MG Road, Pune 411001")  # picked L
    no_l = K12 | {"options": ["S", "M"]}
    state, replies, actions = step(state, {"type": "text", "text": "1", "location": None}, ctx(products=[no_l, MUG]))
    assert actions == [] and state["stage"] == "option" and state["option"] is None and "1. S\n2. M" in replies[1]
