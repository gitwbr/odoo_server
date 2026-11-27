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
The calculator SHALL retain visitor unit calculation and link members to the existing member web order flow without creating orders during estimation.

#### Scenario: Visitor calculates units
- **WHEN** an unauthenticated visitor enters dimensions
- **THEN** the original website page, layout, scripts and calculation history remain unchanged, without rendering the member estimate template or disclosing member pricing

#### Scenario: Member proceeds to ordering
- **WHEN** a member activates the order button
- **THEN** the browser opens `/public_web_order` using the existing customer authentication flow
