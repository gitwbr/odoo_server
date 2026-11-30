## ADDED Requirements
### Requirement: Member estimate card
The enterprise calculator SHALL show identified members a responsive estimate card with width, height, permitted material, quantity, per-item units and an estimated output amount using existing customer pricing and visibility rules.

#### Scenario: Member estimates output
- **WHEN** a member supplies valid dimensions, material and quantity
- **THEN** the calculator displays units and an estimate consistent with applicable output pricing, with exclusions clearly stated

#### Scenario: Restricted price visibility
- **WHEN** the authenticated account cannot view prices
- **THEN** the calculator and its endpoint do not disclose prices

#### Scenario: Invalid or unavailable pricing
- **WHEN** dimensions or quantity are invalid or the material lacks an applicable quotation
- **THEN** the calculator does not display a misleading numeric estimate

### Requirement: Visitor compatibility and member order navigation
The calculator SHALL use the same estimate card for visitors and members, select visitor quotations only from the uniquely named 非會員網路客 customer class on the server, and link members to the existing order flow without creating orders during estimation.

#### Scenario: Visitor calculates units
- **WHEN** an unauthenticated visitor enters dimensions
- **THEN** the shared estimate card displays public pricing from 非會員網路客 and the fixed decorative text 會員專屬價：XXXX, without disclosing member pricing

#### Scenario: Member proceeds to ordering
- **WHEN** a member activates the order button
- **THEN** the browser opens `/public_web_order` using the existing customer authentication flow

#### Scenario: Missing or ambiguous public class
- **WHEN** the public class is missing or has multiple exact-name matches
- **THEN** no quotations are offered and no member class is used as a fallback
