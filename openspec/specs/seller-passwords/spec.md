# seller-passwords Specification

## Purpose

Gives sellers a way back in after a forgotten password without email: the owner resets staff passwords, and the platform operator resets any seller's.

## Requirements

### Requirement: The owner can reset a staff password
The system SHALL let the tenant owner set a new password (at least 10 characters) for a staff member of the same tenant, and SHALL end every session of that staff member. It SHALL refuse an owner as the target.

#### Scenario: Staff forgot their password
- **WHEN** the owner sets a new password for a staff member
- **THEN** the response is 204, the staff member's old tokens get 401, and the new password logs in

#### Scenario: Owner as target
- **WHEN** the owner targets their own user id
- **THEN** the response is 400 and the password is unchanged

#### Scenario: Not the owner
- **WHEN** a staff member calls the route
- **THEN** the response is 403

### Requirement: The operator can reset any seller password
The platform admin command SHALL set a new password for the user with a given email, reading the password from the environment or a prompt, and SHALL end every session of that user.

#### Scenario: Owner forgot their password
- **WHEN** the operator runs `reset-password` for the owner's email
- **THEN** the owner's old tokens get 401 and the new password logs in

#### Scenario: Unknown email
- **WHEN** no user has that email
- **THEN** the command exits with status 2 and changes nothing
