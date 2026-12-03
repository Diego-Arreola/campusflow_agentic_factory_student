# Human PO Clarification — CR-003

1. Duplicate registration must raise a new domain exception
   `DuplicateRegistrationError` (subclass of `CampusFlowError`), consistent
   with the existing `EventNotFoundError` / `CapacityReachedError` pattern.

2. CR-001 (waitlist) is not merged into main and must not be assumed or
   implemented here. Scope CR-003 only to the current baseline register()
   behavior. Waitlist interaction, if any, is CR-001's own concern when
   it is merged later.