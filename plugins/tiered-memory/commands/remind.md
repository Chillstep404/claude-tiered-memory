---
description: Remind me of something in a later session, e.g. /tiered-memory:remind next session finish the video
argument-hint: [when] <what>
---
The user wants a reminder: $ARGUMENTS

Call `add_reminder` from the tiered-memory server. Put what to be reminded of in text, and when ("next session" unless they said "tomorrow", a weekday, "in N days" or a date) in when. If the argument is empty, call `list_reminders` and show them instead. Confirm in one line.
