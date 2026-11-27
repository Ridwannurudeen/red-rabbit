# Requirements Document

## Introduction

A small Kiro-native spec.

## Requirements

### Requirement 1: Login

**User Story:** As a user, I want to log in, so that I see my data.

#### Acceptance Criteria

1. WHEN the password is right, THE System SHALL open a session.
   It SHALL last one hour.
2. WHEN the password is wrong, THE System SHALL refuse the login.
3. **[AC-LOCK]** WHEN three attempts fail, THE System SHALL lock the account.

### Requirement 2: Logout

**User Story:** As a user, I want to log out, so that nobody reuses my session.

#### Acceptance Criteria

1. WHEN the user logs out, THE System SHALL end the session.

---

2. A stray criterion after a rule still belongs to the block.

### Requirement 10: Audit

#### Acceptance Criteria

1. THE System SHALL write an audit line per login.

## Open Design Questions

- None.