---
description: Lock a memory so it never fades or gets cleaned up, e.g. /tiered-memory:lock my name
argument-hint: <which memory>
---
The user wants to lock this memory: $ARGUMENTS

Use `recall` to find it (if nothing matches, offer to `remember` it first). Call `lock_memory` with its id. If several could fit, ask which one. Confirm in one line.
