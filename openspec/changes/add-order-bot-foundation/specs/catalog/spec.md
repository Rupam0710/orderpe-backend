# Spec Delta

## Purpose

Holds the products a tenant sells, with short codes buyers can send on WhatsApp, so the order bot can quote prices and options without the seller typing them.

## ADDED Requirements

### Requirement: Manage products
The system SHALL let staff create, edit, hide and delete products with: code (letters and digits, unique per tenant, case-insensitive), name, price in rupees, optional description, optional image, and an optional list of variant options (for example sizes).

#### Scenario: Duplicate code
- **WHEN** staff saves a product with code "k12" while "K12" exists in the same tenant
- **THEN** the save fails with a duplicate-code error

#### Scenario: Hidden product
- **WHEN** a product is hidden
- **THEN** it is not offered by the bot and service API product lists exclude it unless asked for hidden ones

### Requirement: Order link per product
The system SHALL return with each product a `wa.me` link to the tenant's number with prefilled text that contains the product code, for the seller to paste into Instagram.

#### Scenario: Copy link
- **WHEN** staff reads product K12 for a tenant with number +919800000000
- **THEN** a link of the form https://wa.me/919800000000?text=... containing "K12" is returned

### Requirement: Price snapshot
Orders SHALL store the product name and unit price at the time of ordering, so later product edits do not change past orders.

#### Scenario: Price change after order
- **WHEN** K12 goes from 799 to 899 after an order for K12 was created
- **THEN** that order still shows 799
