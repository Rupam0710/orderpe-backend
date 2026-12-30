# buyer-access Specification

## Purpose

Lets a buyer prove they own a phone number and see, read-only, every order placed from that number across all sellers.

## Requirements

### Requirement: Buyer requests a sign-in code
The system SHALL accept `POST /api/buyer/otp/request {phone}`, normalise the phone to E.164 (10 digits get `+91`), and answer 202 `{phone, expires_in: 300, resend_after: 30}` whether or not the phone has orders. It SHALL refuse more than one request per phone in 30 seconds or more than 5 per phone per hour with 429 `{reason: "rate_limited", retry_after}` and a `Retry-After` header. A new code SHALL invalidate older codes for the same phone.

#### Scenario: Unknown phone
- **WHEN** a phone with no orders requests a code
- **THEN** the answer is the same 202 as for a phone with orders

#### Scenario: Too soon
- **WHEN** the same phone requests again within 30 seconds
- **THEN** the answer is 429 with `Retry-After`

#### Scenario: Bad phone
- **WHEN** the phone is "12ab"
- **THEN** the answer is 422 with `field: "phone"`

#### Scenario: No sender configured
- **WHEN** `BUYER_DEMO_OTP` and `BUYER_OTP_INSTANCE` are both unset
- **THEN** the answer is 503 `{reason: "otp_unavailable"}` and nothing is stored

#### Scenario: Code sent from the operator's number
- **WHEN** `BUYER_OTP_INSTANCE` is set and a seller has the phone as a contact
- **THEN** the code is sent as WhatsApp text from that instance, stored in no seller's chat, and the answer is 202

#### Scenario: Unknown phone or failed send
- **WHEN** no seller knows the phone, or the gateway refuses the send
- **THEN** the answer is still 202, a code is stored for the limits, and nothing reaches the logs except the masked code

#### Scenario: Hourly send cap
- **WHEN** 200 codes have been sent in the last hour
- **THEN** every request answers 503 `{reason: "otp_unavailable"}`

### Requirement: Buyer verifies the code
The system SHALL accept `POST /api/buyer/otp/verify {phone, code}` against the newest unconsumed, unexpired code for that phone. A correct code SHALL be consumed and return 200 `{token, phone}`. A wrong code SHALL return 400 `{reason: "invalid_code", attempts_left}`, and after 3 wrong tries the code SHALL stop working. After 10 wrong tries on one phone within 24 hours, code requests for that phone SHALL return 429 `rate_limited`. An expired or consumed code SHALL return 400 `{reason: "expired"}`.

#### Scenario: Code reused
- **WHEN** a buyer verifies a code that already signed them in
- **THEN** the answer is 400 `expired`

#### Scenario: Three wrong tries
- **WHEN** a buyer sends 3 wrong codes and then the right one
- **THEN** the right one is refused with 400 `expired`

### Requirement: Buyer sessions are separate from seller sessions
Buyer tokens SHALL be opaque, stored hashed, with a 30-day sliding expiry, and checked only against buyer sessions. A seller token SHALL get 401 on `/api/buyer/*`, and a buyer token SHALL get 401 on seller routes. `POST /api/buyer/logout` SHALL end the session (204).

#### Scenario: Seller token on a buyer route
- **WHEN** a seller's token calls `GET /api/buyer/orders`
- **THEN** the answer is 401

#### Scenario: Buyer token on a seller route
- **WHEN** a buyer's token calls `GET /api/orders`
- **THEN** the answer is 401

### Requirement: Demo code is dev-only
When `BUYER_DEMO_OTP` is set, the system SHALL send nothing and accept that code for any phone through the normal verify path, limits included. With `APP_ENV=production` the app SHALL refuse to start while `BUYER_DEMO_OTP` is set.

#### Scenario: Production with demo code
- **WHEN** the app starts with `APP_ENV=production` and `BUYER_DEMO_OTP=000000`
- **THEN** it refuses to start and names `BUYER_DEMO_OTP`

### Requirement: Buyer sees their orders across sellers
`GET /api/buyer/orders?limit&offset` SHALL list, newest first with `X-Total-Count`, every order whose contact phone equals the session phone, at any seller, with seller name and WhatsApp number, status, payment method, total, items, address, location, tracking, timestamps and `pay_token`. `pay_token` SHALL be null unless the order's pay link is live. Tenant and contact ids SHALL NOT be exposed.

#### Scenario: Two sellers
- **WHEN** the demo buyer `+919811110001` lists orders
- **THEN** orders from both Asha Kurtis and Ravi Spices appear

#### Scenario: COD order
- **WHEN** an order is cash on delivery
- **THEN** its `pay_token` is null

#### Scenario: Erased by a seller
- **WHEN** a seller erases the buyer's contact
- **THEN** that seller's orders no longer appear, and other sellers' orders still do

### Requirement: Buyer sees one order with its timeline
`GET /api/buyer/orders/{id}` SHALL return the order as in the list plus `timeline: [{status, at}]` oldest first. An order not placed from the session phone SHALL return 404.

#### Scenario: Someone else's order
- **WHEN** a buyer requests another phone's order id
- **THEN** the answer is 404 `"Not found"`
