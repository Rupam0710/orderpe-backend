# Spec Delta

## Purpose

Connects the app to n8n, which runs every bot flow, reminder and third-party connector: the app pushes business events out, and n8n acts on the app only through a service API.

## ADDED Requirements

### Requirement: Events are delivered at least once
The system SHALL record each business event durably before attempting delivery, POST it to the configured n8n webhook URL, and retry failed deliveries until acknowledged with a 2xx response. Each event SHALL carry a unique id so receivers can drop duplicates.

#### Scenario: n8n is down
- **WHEN** an order is created while n8n is unreachable
- **THEN** the order.created event stays pending and is delivered once n8n is back and redelivery runs

#### Scenario: Event shape
- **WHEN** any event is delivered
- **THEN** its body has id, type, tenant_id, occurred_at and a data object, and an HMAC-SHA256 signature of the body is sent in a header using the shared secret

### Requirement: Event catalogue
The system SHALL emit at least these event types: message.received, contact.opted_out, channel.status_changed, handoff.requested, order.created, order.status_changed.

#### Scenario: Inbound message event
- **WHEN** a buyer sends "K12" to a tenant
- **THEN** a message.received event is emitted with the contact id, phone, text, message id, bot_paused flag and tenant id

### Requirement: Service API for n8n
The system SHALL expose an API that n8n calls with one service key, in which every call names the tenant it acts on. It SHALL cover: run one bot step for an inbound message, read and pause contacts, list products, read orders and change their status, send a text or template message, list orders due for a payment reminder, and send one.

#### Scenario: Missing or wrong service key
- **WHEN** a call arrives without the right service key
- **THEN** it is rejected with 401

#### Scenario: Tenant mismatch
- **WHEN** n8n asks for contact X under tenant A but X belongs to tenant B
- **THEN** the answer is 404

### Requirement: Tenant secrets stay in the app
The system SHALL keep all tenant credentials (WhatsApp tokens, gateway keys) inside the app and SHALL NOT include them in events or service API responses.

#### Scenario: Channel read by n8n
- **WHEN** n8n reads a tenant's channel details
- **THEN** the response has provider and status but no token or key

### Requirement: Bot step endpoint
The system SHALL expose one service endpoint that takes a tenant and an inbound message id, runs the order bot for it, sends any reply, and returns what it did. Running it twice for the same message SHALL act only once.

#### Scenario: n8n retries a step
- **WHEN** n8n calls the bot step twice for the same message id
- **THEN** the buyer gets one reply and the second call returns the first result
