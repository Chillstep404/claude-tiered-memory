---
description: Save facts from a voice note (audio file), transcribed locally, e.g. /tiered-memory:voice C:\Users\me\Desktop\note.m4a
argument-hint: <path to audio file>
---
Call `add_voice_note` from the tiered-memory server with path: $ARGUMENTS. Tell the user in one line what happened. If no local Whisper is installed, tell them the install command from the tool's answer. The audio never leaves their computer.
