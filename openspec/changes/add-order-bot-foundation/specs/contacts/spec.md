# Spec Delta

## Purpose

Keeps one record per buyer per tenant, built from their WhatsApp chats, so orders, opt-in and later CRM features have a stable person to attach to.

## ADDED Requirements

### Requirement: Contact created from first message
The system SHALL create a contact the first time a phone number messages a tenant, keyed by the tenant and the number in E.164 form, and record the WhatsApp profile name when the provider gives one.

#### Scenario: New buyer
- **WHEN** +919800000001 messages tenant A for the first time
- **THEN** tenant A has one contact with that number and its last-inbound time set

#### Scenario: Same number, two tenants
- **WHEN** the same number messages tenant A and tenant B
- **THEN** each tenant has its own separate contact

### Requirement: Opt-in state
The system SHALL store whether a contact has opted in to non-reply messages and when. A contact who sends "STOP" SHALL be opted out, receive one confirmation, and an event SHALL be emitted.

#### Scenario: Buyer sends STOP
- **WHEN** a contact sends "STOP" (any case, surrounding spaces ignored)
- **THEN** the contact is opted out, gets one confirmation reply, and contact.opted_out is emitted

### Requirement: Bot pause
The system SHALL let a contact's bot handling be paused until a given time, by a staff user or by the bot's handoff. While paused, message.received events SHALL carry `bot_paused: true`.

#### Scenario: Staff takes over
- **WHEN** a staff user takes over a conversation
- **THEN** the contact's bot is paused for 24 hours and later events say bot_paused true until it expires or staff resumes it

### Requirement: Contact list
The system SHALL list a tenant's contacts with name, number, last message time, opt-in state and order count, searchable by name or number.

#### Scenario: Search by number fragment
- **WHEN** staff searches "98000"
- **THEN** only contacts whose number contains 98000 are listed
