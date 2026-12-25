"""Messages between sessions, through the real server, commands and hook."""
from __future__ import annotations

import json
import threading
import time

from ccteam import messages
from tests.test_sessions import Session, make_session  # noqa: F401  (fixture)


def call(session: Session, args: str) -> dict:
    code, out, err = session.run(args)
    assert code == 0, err
    return json.loads(out)


def node_id(session: Session) -> str:
    return call(session, "status")["node_id"]


def texts(session: Session, args: str = "") -> list[str]:
    return [m["text"] for m in call(session, f"inbox {args}")["messages"]]


def test_topic_reaches_every_session_and_replies_only_the_sender(make_session) -> None:  # noqa: F811
    a, b, c = make_session(), make_session(), make_session()
    for s in (a, b, c):
        s.wait_for_peers(2)
    for s in (b, c):
        assert s.run("hook wait", env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})[0] == 0
    sent = call(a, "publish 'build is broken' --wants-reply")
    assert sorted(sent["delivered_to"]) == sorted([node_id(b), node_id(c)])

    for s in (b, c):
        code, out, err = s.run("hook wait")
        assert code == 2 and not out
        assert "build is broken" in err and node_id(a) in err and "another Claude session" in err
        assert f"reply_to='{sent['id']}'" in err
    # Handed over once.
    assert not any(m["new"] for m in call(b, "inbox")["messages"])

    reply = call(b, f"publish 'on it' --reply-to {sent['id']} --wants-reply")
    assert reply["not_listening"] == [node_id(a)] and "/reload-plugins" in reply["note"]
    code, _, err = a.run("hook wait")
    assert code == 2 and "on it" in err and "No reply is needed" in err
    assert "on it" not in texts(c)


def test_waiting_hook_returns_when_a_message_comes(make_session) -> None:  # noqa: F811
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    result: list = []
    waiting = threading.Thread(target=lambda: result.extend(b.run("hook wait")))
    waiting.start()
    time.sleep(2)
    assert waiting.is_alive()
    call(a, "publish hello")
    waiting.join(5)
    assert result and result[0] == 2 and "hello" in result[2]


def test_reply_and_message_follow_a_session_that_reconnected(make_session) -> None:  # noqa: F811
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    old = node_id(a)
    sent = call(a, "publish question --wants-reply")
    a.close()
    a = make_session(continues=a)
    a.wait_for_peers(1)
    new = node_id(a)
    at_once = call(b, "publish everyone")
    assert at_once["not_listening"] == [new] and at_once["not_reached"] == []
    assert new != old and new.rsplit("-", 1)[0] == old.rsplit("-", 1)[0]
    time.sleep(3)  # b has heard of it; the old one has not timed out yet
    for args in (f"answer --reply-to {sent['id']}", f"direct --to {old}"):
        result = call(b, f"publish {args}")
        assert result["not_listening"] == [new], result
    assert {"answer", "direct"} <= set(texts(a))


def test_new_session_gets_what_was_meant_for_the_one_before_it(make_session) -> None:  # noqa: F811
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    old = node_id(a)
    sent = call(a, "publish question --wants-reply")
    a.close()
    time.sleep(9)  # gone, also for b
    code, _, err = b.run(f"publish early --reply-to {sent['id']}")
    assert code == 1 and "is not connected" in err

    a = make_session()  # a new conversation, not a continued one
    a.wait_for_peers(1)
    time.sleep(3)
    for args in (f"answer --reply-to {sent['id']}", f"direct --to {old}"):
        result = call(b, f"publish {args}")
        assert result["not_listening"] == [node_id(a)] and old in result["redirected"]
    code, _, err = a.run("hook wait")
    assert code == 2 and "answer" in err and f"meant for session {old}, which is gone" in err

    c = make_session()
    c.wait_for_peers(2), b.wait_for_peers(2)
    code, _, err = b.run(f"publish which --reply-to {sent['id']}")
    assert code == 1 and "choose one" in err and node_id(a) in err and node_id(c) in err


def test_reply_finds_a_visitor_that_reconnected_in_its_own_project(make_session) -> None:  # noqa: F811
    b, visitor = make_session(), make_session("elsewhere")
    b.wait_for_peers(0), visitor.wait_for_peers(0)
    time.sleep(3)
    sent = call(visitor, f"publish question --project {b.root}")
    visitor.close()
    visitor = make_session("elsewhere", continues=visitor)
    visitor.wait_for_peers(0)
    time.sleep(8)  # its visit to b's project has timed out
    result = call(b, f"publish answer --reply-to {sent['id']}")
    assert result["not_listening"] == [node_id(visitor)], result
    assert "answer" in texts(visitor)

    # Nor does its place go to whoever else is in b's project.
    bystander = make_session()
    visitor.close()
    time.sleep(9)
    code, _, err = b.run(f"publish again --reply-to {sent['id']}")
    assert code == 1 and "is not connected" in err
    assert "again" not in texts(bystander)

    visitor = make_session("elsewhere")
    visitor.wait_for_peers(0)
    time.sleep(3)
    result = call(b, f"publish later --reply-to {sent['id']}")
    assert result["not_listening"] == [node_id(visitor)]


def test_session_without_the_waiting_hook_hears_when_it_edits(make_session) -> None:  # noqa: F811
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    assert call(a, "publish hello")["not_listening"] == [node_id(b)]
    # Just opened: its hook may still be on the way, so not a word yet.
    assert b.hook("post", b.root / "f.py")[1] == ""
    time.sleep(messages.HOOK_START_S)
    out = json.loads(b.hook("post", b.root / "f.py")[1])
    assert "hello" in out["hookSpecificOutput"]["additionalContext"]
    assert "/reload-plugins" in out["systemMessage"]
    assert b.hook("post", b.root / "f.py")[1] == ""  # once
    assert b.run("hook wait", env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})[0] == 0
    assert call(a, "publish again")["delivered_to"] == [node_id(b)]
    assert b.hook("post", b.root / "f.py")[1] == ""  # left to the hook now
    assert b.run("hook wait")[0] == 2


def test_headless_run_never_waits(make_session) -> None:  # noqa: F811
    a = make_session()
    a.wait_for_peers(0)
    started = time.monotonic()
    code, _, _ = a.run("hook wait", env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
    assert code == 0 and time.monotonic() - started < 5


def test_newcomer_can_read_what_it_missed_without_being_interrupted(make_session) -> None:  # noqa: F811
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    call(a, "publish 'moved the config'")
    call(a, f"publish 'just for you' --to {node_id(b)}")
    a.close()  # the messages now live in b alone
    c = make_session()
    deadline = time.monotonic() + 15
    while not texts(c) and time.monotonic() < deadline:
        time.sleep(0.3)
    found = call(c, "inbox")["messages"]
    assert [m["text"] for m in found] == ["moved the config"]
    assert not found[0]["new"]


def test_other_topics_and_other_projects(make_session) -> None:  # noqa: F811
    a, b, other = make_session(), make_session(), make_session("elsewhere")
    a.wait_for_peers(1), b.wait_for_peers(1), other.wait_for_peers(0)
    time.sleep(3)
    sent = call(a, "publish 'green' --topic builds")
    assert sent["not_subscribed"] == [node_id(b)] and texts(b) == []

    sent = call(other, f"publish 'api changed' --project {a.root}")
    assert sorted(sent["not_listening"]) == sorted([node_id(a), node_id(b)])
    reply = call(a, f"publish 'thanks' --reply-to {sent['id']}")
    assert len(reply["not_listening"]) == 1
    assert "thanks" in texts(other) and "thanks" not in texts(b)

    code, _, err = a.run("publish x --to nobody-1-ffff")
    assert code == 1 and "no session nobody-1-ffff" in err


class FakeNode:
    class identity:
        node_id = "me"


def message(n: int, text: str = "t", topic: str = "project") -> dict:
    return {"id": str(n), "topic": topic, "to": "", "text": text, "sender": "s", "host": "h",
            "project": "p", "sent_at": time.time() + n, "reply_to": "", "wants_reply": False}


def test_old_messages_are_forgotten_but_unread_ones_are_not() -> None:
    node = FakeNode()
    board = messages.Board(node)
    for n in range(80):
        board.accept(node, message(n))
    assert len(board.recent()) == 80
    board.mark_read([str(n) for n in range(80)])
    board.trim()
    assert [m["id"] for m in board.recent()] == [str(n) for n in range(30, 80)]


def test_delivery_fits_and_leaves_the_rest_for_later() -> None:
    text, ids = messages.deliver([message(n, "x" * messages.MAX_TEXT) for n in range(3)])
    assert ids == ["0"] and len(text) < 10_000


def test_runaway_publishing_is_stopped() -> None:
    board = messages.Board(FakeNode())
    for _ in range(messages.MAX_PER_MINUTE):
        board.check_rate()
    try:
        board.check_rate()
    except messages.MessageError:
        return
    raise AssertionError("not stopped")
