---
description: Forget mode - this chat saves nothing (facts, chat log, session summary). /tiered-memory:private off to stop
argument-hint: [off]
---
The user wants forget mode $ARGUMENTS for this chat (empty means on).

Call the `private_mode` tool from the tiered-memory server with on=false if the argument is "off", otherwise on=true. Then tell the user in one line whether forget mode is on or off. While it's on, don't call `remember` or any other saving tool, even if something seems worth remembering.
