# chat-list Specification

## Purpose

Lets sellers see why the bot stopped answering a buyer, each chat's latest message, and which chats the bot handed over and still need a human reply.

## Requirements

### Requirement: Contacts show why the bot is paused
The system SHALL record a reason with every bot pause (`asked`, `not_understood`, `daily_cap` for bot handoffs; `takeover` for staff or service pauses) and SHALL return it as `paused_reason` only while the pause is in effect.

#### Scenario: Staff takeover
- **WHEN** staff take over a chat
- **THEN** the contact has `paused_reason: "takeover"`

#### Scenario: Buyer asks for a human
- **WHEN** the bot hands off because the buyer asked
- **THEN** the contact has `paused_reason: "asked"`

#### Scenario: Pause lapsed or resumed
- **WHEN** the pause has expired or the chat was resumed
- **THEN** `paused_reason` is null

### Requirement: The contact list shows the last message and filters chats that need a reply
The contact list SHALL include each contact's latest message (or null) and SHALL accept a `needs_reply` filter that keeps only contacts whose bot handed over and is still paused (or all others). Staff takeovers SHALL NOT count as needing a reply, here or in the dashboard's `pending_handoffs`. The total count SHALL match the filter.

#### Scenario: Last message preview
- **WHEN** a contact's newest message is an outbound text
- **THEN** its list item has `last_message` with that text, `direction: "out"` and its time

#### Scenario: Needs reply tab
- **WHEN** the list is requested with `needs_reply=true`
- **THEN** only contacts the bot handed over and that are still paused are returned, and `X-Total-Count` counts only them

#### Scenario: Staff took over
- **WHEN** staff took over a chat
- **THEN** it is not in `needs_reply=true` and not counted in `pending_handoffs`
