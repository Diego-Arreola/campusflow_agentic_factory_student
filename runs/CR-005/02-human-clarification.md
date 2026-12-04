# Human PO Clarification — CR-005

1. Priority users are explicitly designated, not inferred from role or
   history. A user is priority only if the caller passes
   `is_priority_user=True` at registration time. There is no stored role system
   (Student/Organizer/Administrator) tying a user to priority.

2. A "popular" event is explicitly flagged by the organizer, not computed
   from capacity or registration counts. Add an `is_popular: bool` field
   to event creation (default `False`). Priority queue-jumping
   only applies when `is_popular=True`; on non-popular events, a priority
   user's registration follows the exact same FIFO waitlist behavior as
   any other user.

3. When a popular event is full, a priority user's registration still
   enters WAITLISTED (never ACTIVE above capacity — AC-03.3 is respected).
   However, the registration is inserted at the FRONT of the waitlist
   queue, ahead of every non-priority user already waiting, instead of
   being appended at the back like a normal FIFO entry. When a cancellation
   triggers promotion, the service still promotes whoever is currently
   first in queue, so a priority user is placed before any
   non-priority user who was waiting longer, but never skips ahead of
   another priority user who arrived before them (priority users keep
   FIFO order among themselves).

4. CR-005 depends on CR-001's waitlist (RegistrationStatus.WAITLISTED,
   get_oldest_waitlisted/promote_waitlisted in repository.py) and must be
   implemented strictly as a reordering rule on top of that existing
   queue,  not as a separate or duplicate waiting mechanism.