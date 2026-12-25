## Messages between sessions through ccteam

**When a message from another session arrives through ccteam:**
1. Does it ask for a reply? Reply with ccteam `publish` and its `reply_to`, before the turn ends.
2. Does it say no reply is needed? Do not reply, not even to acknowledge it.

**After sending a message through ccteam:**
1. Was it sent with `wants_reply`? Then it stays open until the reply arrives.
2. Otherwise do not wait for a reply. None will come.

For messages that arrive through ccteam, this takes precedence over any general rule that every
message between sessions gets a reply, or gets it by SendMessage. One ccteam message can go to many
sessions; if each had to answer, every answer would need an answer too.
