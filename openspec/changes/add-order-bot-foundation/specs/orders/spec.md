# Spec Delta

## Purpose

Turns a buyer's WhatsApp chat into a logged order, collects payment to the seller's own UPI ID without the platform touching the money, and keeps buyer and seller informed until delivery.

## ADDED Requirements

### Requirement: Bot quotes a product from its code
When an active-bot contact sends a message containing a visible product code, the system SHALL reply with the product name, price, image if any, and its variant options as a numbered list.

#### Scenario: Code in prefilled wa.me text
- **WHEN** a buyer sends "Hi, I want K12" and K12 is visible
- **THEN** the bot replies with K12's name, price and numbered size options

#### Scenario: Unknown text with no conversation in progress
- **WHEN** a buyer sends text with no product code and no order in progress
- **THEN** the bot replies with up to 10 visible products (code, name, price) and says "reply HELP to talk to the seller"

#### Scenario: More than 10 products
- **WHEN** the tenant has more than 10 visible products and the buyer replies "MORE"
- **THEN** the bot shows the next 10, and after the last page it starts again from the first

### Requirement: Bot collects order details
The bot SHALL collect, in order: variant (if the product has options), quantity (1 to 20), buyer name, and delivery address (text or location pin). Then it SHALL show a summary with the total and ask the buyer to confirm or cancel. If the tenant allows cash on delivery, it SHALL ask for UPI or COD.

#### Scenario: Invalid answer
- **WHEN** the bot asks for a size from options 1-3 and the buyer replies "7"
- **THEN** the bot repeats the question with the valid options

#### Scenario: Buyer cancels at summary
- **WHEN** the buyer replies "cancel" at the summary
- **THEN** no order is created and the conversation state is cleared

#### Scenario: Abandoned conversation
- **WHEN** a buyer replies more than 24 hours after the bot's last question
- **THEN** the old conversation is dropped and the message is handled as a fresh one

### Requirement: Order created on confirmation
On confirmation the system SHALL create an order with a per-tenant sequential number, the contact, line snapshot, total, address and payment method, and emit order.created. A UPI order starts as awaiting_payment; a COD order starts as confirmed.

#### Scenario: UPI order confirmed
- **WHEN** a buyer confirms 2 × K12 (M) at 799
- **THEN** order #1 exists with total 1598, status awaiting_payment, and order.created is emitted

### Requirement: UPI pay link
For a UPI order, the system SHALL send the buyer an https pay link. The pay page SHALL show the seller name, order number, amount, a UPI QR code and an "open UPI app" button, both encoding a UPI intent to the tenant's VPA with the amount and the order number as the note. The platform SHALL NOT receive or hold the money.

#### Scenario: Pay page content
- **WHEN** the buyer opens the pay link for order #1 of a tenant with VPA asha@okicici
- **THEN** the page shows ₹1598 and a QR/button for upi://pay with pa=asha@okicici, am=1598.00, cu=INR and a note containing "#1"

#### Scenario: Pay link for another tenant's order
- **WHEN** someone opens a pay link with a token that does not exist
- **THEN** the page returns 404

### Requirement: Payment claimed and confirmed
A buyer reply of "PAID" or a payment screenshot while an order is awaiting_payment SHALL move it to payment_claimed. Only staff SHALL mark an order paid.

#### Scenario: Buyer says paid
- **WHEN** the buyer sends "paid" with order #1 awaiting_payment
- **THEN** order #1 becomes payment_claimed and the buyer is told the seller will verify

### Requirement: Order lifecycle
Staff SHALL move orders along awaiting_payment → payment_claimed → paid → shipped → delivered, with confirmed (COD) → shipped. Staff SHALL be able to cancel any order not yet shipped. Each change SHALL emit order.status_changed and SHALL notify the buyer for paid, shipped (with optional tracking text), delivered and cancelled.

#### Scenario: Ship with tracking
- **WHEN** staff marks a paid order shipped with tracking "DTDC 123"
- **THEN** the buyer receives a message containing "DTDC 123" (or the mapped template, outside the window)

#### Scenario: Illegal move
- **WHEN** staff tries to mark a delivered order as awaiting_payment
- **THEN** the change is refused

### Requirement: Unpaid reminder
The system SHALL send one payment reminder for an order still awaiting_payment after the tenant's reminder delay (default 6 hours), sent as a utility message, and never more than one per order.

#### Scenario: Reminder sent once
- **WHEN** order #1 is still awaiting_payment 6 hours after creation and the reminder job runs twice
- **THEN** the buyer receives exactly one reminder

### Requirement: Handoff to the seller
The bot SHALL hand the conversation to the seller when the buyer sends "HELP", after 3 unrecognised replies in a row, or after a configurable number of bot replies to that contact in a day (default 20). On handoff the bot pauses for that contact, tells the buyer the seller will reply, and handoff.requested is emitted.

#### Scenario: Buyer asks for help
- **WHEN** the buyer sends "help"
- **THEN** the bot replies once that the seller will answer, pauses, and handoff.requested is emitted

### Requirement: Orders API
The system SHALL list the tenant's orders newest first, filterable by status, each with number, buyer, items, total, payment method, status, age and the status changes allowed next. It SHALL export the filtered list as CSV.

#### Scenario: Filter payment_claimed
- **WHEN** staff filters by payment_claimed
- **THEN** only orders in that status are listed

### Requirement: Conversation API
The system SHALL return the message thread for any contact and let staff send a reply, take over (pause the bot) and resume the bot, so staff can answer handed-off buyers without the phone.

#### Scenario: Staff replies
- **WHEN** staff sends a reply in a handed-off conversation within the 24h window
- **THEN** the buyer receives it and it appears in the thread as outbound
