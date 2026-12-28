# Spec Delta

## Purpose

Lets many seller businesses share one deployment while each sees and changes only its own data, through staff accounts that log in to the API.

## ADDED Requirements

### Requirement: Platform admin creates tenants
The system SHALL let a platform admin create a tenant with a business name, UPI ID (VPA), display name for payments, and one owner user. Self-serve signup is not offered.

#### Scenario: Admin creates a tenant
- **WHEN** the admin creates tenant "Asha Kurtis" with owner email asha@example.com and VPA asha@okicici
- **THEN** the tenant exists, the owner can log in with the password set at creation, and the tenant has no products, contacts or orders

#### Scenario: Invalid VPA rejected
- **WHEN** the admin enters a VPA without an "@" handle
- **THEN** the tenant is not created and the error names the VPA field

### Requirement: Staff log in to the API
The system SHALL authenticate staff users by email and password and issue a bearer session token that expires after 14 days of inactivity and is revoked on logout. Passwords and tokens SHALL be stored only as hashes.

#### Scenario: Correct login
- **WHEN** a staff user submits the right email and password
- **THEN** they receive a session token that works on their own tenant's endpoints

#### Scenario: Logout revokes the token
- **WHEN** a staff user logs out and then calls an endpoint with the same token
- **THEN** the call is rejected with 401

#### Scenario: Wrong password
- **WHEN** a staff user submits a wrong password
- **THEN** login fails with a message that does not reveal whether the email exists

### Requirement: Owner manages staff
The system SHALL let a tenant owner add and remove staff users of their own tenant. Staff users SHALL NOT manage other users or tenant settings.

#### Scenario: Staff cannot change settings
- **WHEN** a non-owner staff user calls a tenant settings endpoint
- **THEN** access is refused

### Requirement: Tenant data isolation
Every record that belongs to a tenant SHALL be readable and writable only through that tenant's users or through service calls that name that tenant. No endpoint SHALL return another tenant's data.

#### Scenario: Cross-tenant access refused
- **WHEN** a user of tenant A requests an order id that belongs to tenant B
- **THEN** the system answers "not found" and reveals nothing about the order
