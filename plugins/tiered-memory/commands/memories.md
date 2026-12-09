---
description: Show everything in tiered memory, grouped by tier
argument-hint: "[tier or kind, optional]"
---
Call the `list_memories` tool from the tiered-memory server (tier "all", or the tier/kind the user gave: $ARGUMENTS) and show the result grouped by tier in a readable list, without ids unless asked. Then list any grey-area memories and ask the user whether each one is true, so you can call `confirm_memory` or `forget_memory`.
