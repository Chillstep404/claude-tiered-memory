---
description: Never save something (a topic, word or phrase), e.g. /tiered-memory:never my health
argument-hint: <topic, word or phrase>
---
The user wants this never saved in memory: $ARGUMENTS

If that is empty, call `list_never_save` and show the rules. Otherwise call `never_save` with it as the rule. If saved memories already match, list them briefly and ask whether to delete them; only call `never_save` again with delete_existing=true if the user says yes. Confirm in one line.
