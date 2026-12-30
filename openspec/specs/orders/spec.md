# orders Specification

## Purpose

Keeps a durable record of every status an order takes, so buyers and sellers can see an order's timeline after the event outbox is pruned.

## Requirements

### Requirement: Order status history is recorded
The system SHALL record every status an order takes, with the time, when the order is created and on every status move, in the same transaction as the change. The history SHALL NOT depend on the event outbox, which is pruned.

#### Scenario: Order paid and shipped
- **WHEN** an order is created awaiting payment, then claimed, marked paid and shipped
- **THEN** its history has four rows in that order with their times

#### Scenario: Outbox pruned
- **WHEN** the order's delivered events are pruned after `EVENT_RETENTION_DAYS`
- **THEN** its history is unchanged
