# Messages and machine keys

## Messages

Sessions publish to topics; a session receives the topics it subscribes to.
Every session subscribes to `project`. A message to one session is the same
message with a recipient instead of a topic.

There is no broker. The publisher sends the message to every session in the
project over the connections the locks use, and each answers whether it kept
it, so publishing reports who received it, who is not subscribed and who
could not be reached. To send in another project, a session joins it as a
guest, as it does to lock a file there.

**History.** Nothing is written to disk: a message in the project directory
would be one more thing that leaks when the project is copied. Each session
keeps the last 50 messages per topic from the past day, and never drops one
Claude has not seen. A session that starts or subscribes asks the others for
theirs. It can look those up with `inbox`, but is not interrupted for them.
When the last session closes, they are gone. Messages to one session are
never passed on.

**Addresses.** A node ID ends in a part that is new each time the MCP server
starts, so that locks of the previous one are dropped. What precedes it comes
from Claude Code's session ID, which stays the same when the server is
reconnected and when the session is closed and continued. A message to any ID
a session has had reaches it.

When that session is gone, the message goes to the one now open in the same
project on the same machine, because people often carry on in a new
conversation. It is told who the message was meant for. If several are open
there, the sender has to choose. Session names were considered for this and
rejected: most sessions have none, and Claude Code offers no documented way
to read them.

A session can write from outside its own project. A reply that no longer finds
it there is sent in its own project.

**Replies.** A reply goes only to the sender of the message it answers, and
never asks for a reply itself. Otherwise one message to five sessions could
bring five replies on the topic, each to be answered by five. A message says
whether a reply is wanted. A session that publishes more than 20 messages in
a minute is refused, as a last stop for two sessions that keep each other
going.

**Authority.** What reaches Claude is presented as a colleague's request, to
act on within the work and permissions the session already has. It cannot
approve anything for the user. A blunter wording, that it carries none of the
user's authority, made sessions refuse harmless requests.

## Waking a session

`ccteam hook wait` runs in the background from the SessionStart, PostToolUse
and Stop hooks with `asyncRewake`. It asks the session's server for messages and stays
connected until there are some, then exits with code 2, on which Claude Code
hands its output to Claude, starting a turn if the session is idle. A wait
ends with the messages it hands over, so the next tool call, or else the end
of the turn, starts another. A new wait replaces an older one. Without the
start after tool calls, a session in a long turn heard one message and then
nothing until the turn ended. It costs about 0.15 s of processor time per
tool call, in the background, so Claude is not held up.

Claude Code loads hooks when a session opens or on `/reload-plugins`, not when
the MCP server is reconnected. A session opened before the plugin had this
hook therefore receives messages without noticing. Its server knows, since
nothing has ever asked it for messages. The publisher is told, under
`not_listening`; `status` and `inbox` say so in the session itself; and the
hook that runs after an edit, which such a session does have, hands over what
is waiting and tells the user to run `/reload-plugins`.

A headless run (`claude -p`) does not exit while such a hook is running. There
the hook only looks for messages, after a tool call and at the end of a turn,
and never waits.

Claude Code's channels do the same job, but a plugin that is not on
Anthropic's list needs a command line flag at every start.

## Machine keys

Each machine has a private key in `~/.ccteam/machine.key`, made on first use,
which never leaves it. The public half is put in the project, in
`.ccteam/nodes/`, where the other machines find it. A secret shared through
the project was considered first and rejected: it would be known to anyone
who gets a copy of the project, and it would cross the network in the clear
each time it is read over NFS.

- Announces are signed (Ed25519). One from a machine without a key in the
  project is ignored; `peers` lists it under `not_admitted`.
- Everything between two sessions, locks included, is encrypted with a key
  derived from their machines' keys (X25519, HKDF, ChaCha20-Poly1305). That
  also proves the sender's machine. A frame names its sender, its recipient
  and a number, so a recorded one is not accepted again, nor by a later
  session.
- A message is signed by its author's machine, so a newcomer can rely on it
  whoever passes it on.

**Admission is write access to the project.** Whoever can write there could
change the code directly. To shut a machine out, take away that access and
delete its file; the others notice within 30 seconds. Deleting the file alone
does not do it, as the machine puts it back when a session starts.

`.ccteam/nodes/` is kept out of git, or a pull request could admit a machine.

**Not covered.** Someone on the network can see that sessions exist and what
their projects are called, and can disturb discovery, for example by
replaying a departed session's announce to one that has just started. The
result is unlocked edits with a warning, not a forged lock or message.

With NATS, none of this applies: separate copies have no directory in common
to put keys in. Messaging is not available there, and access is controlled by
the NATS server.
