# Spec Delta

## Purpose

Connects each tenant's WhatsApp number through either the official Cloud API or the unofficial WhatsApp Web connection, receives buyer messages once, and sends replies under WhatsApp's window and template rules.

## ADDED Requirements

### Requirement: Connect a number with a chosen provider
The system SHALL let a tenant owner connect exactly one WhatsApp number using either provider: "official" (Cloud API credentials) or "unofficial" (scan a QR code with the phone). Choosing "unofficial" SHALL require the owner to accept a ban-risk notice first.

#### Scenario: Unofficial connect by QR
- **WHEN** the owner chooses unofficial, accepts the notice, and scans the returned QR with WhatsApp
- **THEN** the channel shows status "connected" with the linked phone number

#### Scenario: Official connect with credentials
- **WHEN** the owner submits a phone number id and access token that Meta accepts
- **THEN** the channel shows status "connected"; the token is never returned by any endpoint

#### Scenario: Unofficial without accepting the notice
- **WHEN** the owner chooses unofficial without accepting the ban-risk notice
- **THEN** no QR is returned and nothing is connected

### Requirement: Switch provider
The system SHALL let the owner disconnect and reconnect the number with the other provider, keeping contacts, messages and orders.

#### Scenario: Switch from unofficial to official
- **WHEN** the owner disconnects an unofficial channel and connects the official one
- **THEN** existing contacts and order history are unchanged and new messages flow through the official provider

### Requirement: Channel status visible
The system SHALL report the channel status (connected, disconnected, needs QR rescan) and emit an event when it changes.

#### Scenario: Phone logged out
- **WHEN** the unofficial session is logged out from the phone
- **THEN** the channel status reads "needs QR rescan" and a channel.status_changed event is emitted

### Requirement: Receive messages exactly once
The system SHALL accept inbound messages only from the gateway with a valid per-channel secret, store each message once per provider message id, and attach it to the tenant that owns the channel. Text, image and location messages SHALL be stored; other types are stored with their type and no content.

#### Scenario: Duplicate delivery
- **WHEN** the gateway delivers the same inbound message twice
- **THEN** one message is stored and one message.received event is emitted

#### Scenario: Bad secret
- **WHEN** a webhook arrives with a missing or wrong channel secret
- **THEN** it is rejected with 401 and nothing is stored

### Requirement: Send within the 24-hour window
The system SHALL send free-form messages to a contact only within 24 hours of that contact's last inbound message. Outside the window it SHALL send only an approved template on the official provider, and SHALL refuse the send on the unofficial provider.

#### Scenario: Free-form inside window
- **WHEN** a reply is sent 2 hours after the buyer's last message
- **THEN** it is delivered as a normal text message and stored as outbound

#### Scenario: Outside window, official provider
- **WHEN** an order-shipped notice is sent 3 days after the buyer's last message and the tenant has a template mapped for "order_shipped"
- **THEN** the template is sent with the order values filled in

#### Scenario: Outside window, no template
- **WHEN** a send outside the window has no mapped template, or the channel is unofficial
- **THEN** the send is refused with reason "outside_window" and nothing reaches WhatsApp

### Requirement: Outbound message record
The system SHALL store every outbound message with its category (service, utility or marketing), provider message id and delivery status, so message cost can be computed later from configured rates.

#### Scenario: Delivery status update
- **WHEN** the gateway reports a sent message as delivered, then read
- **THEN** the stored message status moves to delivered, then read
