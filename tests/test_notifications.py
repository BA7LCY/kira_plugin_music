from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


def test_find_notifications_reads_batch_and_deduplicates(plugin_import):
    notifications = plugin_import("kira.notifications")
    marker = notifications.MARKER_KEY
    facts = notifications.FACTS_KEY
    event = SimpleNamespace(
        extra={marker: "t1", facts: {"status": "failed"}},
        messages=[
            SimpleNamespace(extra={marker: "t1", facts: {"status": "failed"}}),
            SimpleNamespace(extra={marker: "t2", facts: {"status": "ok"}}),
            SimpleNamespace(extra=None),
        ],
    )
    found = notifications.find_notifications(event)
    assert [item[0] for item in found] == ["t1", "t2"]
    assert found[0][1] == {"status": "failed"}
    assert found[1][1] == {"status": "ok"}


def test_find_notifications_reads_single_event(plugin_import):
    notifications = plugin_import("kira.notifications")
    event = SimpleNamespace(
        extra=None,
        message=SimpleNamespace(
            extra={
                notifications.MARKER_KEY: "t1",
                notifications.FACTS_KEY: {"status": "failed"},
            }
        ),
    )
    found = notifications.find_notifications(event)
    assert len(found) == 1
    assert notifications.find_notifications(None) == []
    assert notifications.find_notifications(SimpleNamespace(extra={}, messages=[])) == []


def test_task_accepted_guidance_asks_model_to_mention_song(plugin_import):
    notifications = plugin_import("kira.notifications")
    guidance = notifications.TASK_ACCEPTED_GUIDANCE
    assert "无需重复调用" in guidance
    assert "自然带出已选歌曲的歌名和歌手" in guidance
    assert "不要汇报任务编号或发送过程" in guidance
    assert "不要声称已经发送成功或承诺结果" in guidance


def test_notification_target_from_event(plugin_import):
    notifications = plugin_import("kira.notifications")
    session = SimpleNamespace(adapter_name="qq", session_type="gm", peer_id="g1")
    adapter = SimpleNamespace(name="qq", platform="qq")
    message = SimpleNamespace(
        group=SimpleNamespace(group_id="g1"), self_id="bot-1"
    )
    event = SimpleNamespace(
        session=session,
        adapter=adapter,
        messages=[message],
        supported_elements=["text", "record"],
        self_id="",
    )
    target = notifications.NotificationTarget.from_event(event)
    assert target is not None
    assert target.session is session
    assert target.adapter is adapter
    assert target.group is message.group
    assert target.self_id == "bot-1"
    assert target.supported_elements == ["text", "record"]
    assert notifications.NotificationTarget.from_event(None) is None
    assert (
        notifications.NotificationTarget.from_event(
            SimpleNamespace(session=None, adapter=adapter)
        )
        is None
    )


def test_build_notification_prompt_is_model_only(plugin_import):
    notifications = plugin_import("kira.notifications")
    prompt = notifications.build_notification_prompt(
        {"task_id": "t1", "status": "failed", "error": "发送失败"}
    )
    assert "<kira_music_result>" in prompt
    assert "</kira_music_result>" in prompt
    assert '"status": "failed"' in prompt
    assert "不要调用工具" in prompt
    assert "不要编造" in prompt
    assert "status 为 failed 或 uncertain" in prompt


def test_build_notification_event_and_publish(plugin_import, kira_root):
    from core.chat import Group, KiraIMMessage, KiraMessageEvent, MessageChain, Session, User
    from core.chat.message_elements import Text

    notifications = plugin_import("kira.notifications")
    session = Session(
        adapter_name="qq",
        session_type="gm",
        peer_id="g1",
        session_title="测试群",
    )
    adapter = SimpleNamespace(name="qq", platform="qq")
    message = KiraIMMessage(
        message_id="m1",
        self_id="bot-1",
        chain=MessageChain([Text("原始消息")]),
        timestamp=1,
        sender=User(user_id="u1", nickname="用户"),
        group=Group(group_id="g1", group_name="测试群"),
        is_mentioned=True,
    )
    source = KiraMessageEvent(
        supported_elements=["text", "record"],
        timestamp=1,
        message=message,
        adapter=adapter,
    )
    target = notifications.NotificationTarget.from_event(source)
    assert target is not None
    event = notifications.build_notification_event(
        target, "t1", {"task_id": "t1", "status": "failed"}
    )
    assert event.session.sid == source.session.sid
    assert event.session is not source.session
    assert event.message.message_id == "kira_music_t1"
    assert event.message.sender.user_id == "system_proactive"
    assert event.message.extra[notifications.MARKER_KEY] == "t1"
    assert event.message.extra[notifications.FACTS_KEY]["status"] == "failed"
    assert event.is_mentioned is True
    assert [type(item).__name__ for item in event.message.chain.message_list] == ["Text"]
    found = notifications.find_notifications(event)
    assert found == [("t1", {"task_id": "t1", "status": "failed"})]


def test_publish_notification_uses_event_bus_and_swallows_errors(plugin_import):
    notifications = plugin_import("kira.notifications")
    session = SimpleNamespace(adapter_name="qq", session_type="dm", peer_id="u1")
    target = notifications.NotificationTarget(
        session=session,
        adapter=SimpleNamespace(name="qq"),
        supported_elements=["text"],
        self_id="bot-1",
    )
    published = []

    class Bus:
        async def publish(self, event):
            published.append(event)

    ctx = SimpleNamespace(event_bus=Bus())

    async def scenario():
        await notifications.publish_notification(
            ctx, target, "t1", {"task_id": "t1", "status": "failed"}
        )
        await notifications.publish_notification(
            ctx, None, "t2", {"task_id": "t2", "status": "failed"}
        )

    asyncio.run(scenario())
    assert len(published) == 1
    assert published[0].message.extra[notifications.MARKER_KEY] == "t1"


def test_publish_notification_failure_does_not_raise(plugin_import):
    notifications = plugin_import("kira.notifications")
    session = SimpleNamespace(adapter_name="qq", session_type="dm", peer_id="u1")
    target = notifications.NotificationTarget(
        session=session,
        adapter=SimpleNamespace(name="qq"),
        supported_elements=["text"],
        self_id="bot-1",
    )

    class Bus:
        async def publish(self, event):
            raise RuntimeError("bus down")

    ctx = SimpleNamespace(event_bus=Bus())

    async def scenario():
        await notifications.publish_notification(
            ctx, target, "t1", {"task_id": "t1", "status": "failed"}
        )

    asyncio.run(scenario())
