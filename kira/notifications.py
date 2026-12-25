from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from typing import Any

from ..core.logging import logger

MARKER_KEY = "kira_music_marker"
FACTS_KEY = "kira_music_facts"
TASK_ACCEPTED_GUIDANCE = (
    "无需重复调用。请按当前人设自然接话，并在回复里自然带出已选歌曲的歌名和歌手；"
    "不要汇报任务编号或发送过程，不使用固定话术，不要声称已经发送成功或承诺结果。"
    "最多回复一个 <msg>，此前已回应则无需再次回复。"
    "如果用户随后明确要求换一种发送方式（例如要文件或卡片），可以再次调用 play_music，"
    "用 candidate_index 和 send_mode 重发同一首歌，不必重新搜索。"
)
TOOL_GUARD_TEXT = "本轮只汇报音乐插件的后台任务结果，不调用工具或重发媒体。"


@dataclass(slots=True)
class NotificationTarget:
    """后台任务完成后通知主模型所需的会话快照。"""

    session: Any
    adapter: Any
    supported_elements: list[str]
    self_id: str
    group: Any = None

    @classmethod
    def from_event(cls, event: Any) -> NotificationTarget | None:
        if event is None:
            return None
        session = getattr(event, "session", None)
        adapter = getattr(event, "adapter", None)
        if session is None or adapter is None:
            return None
        messages = getattr(event, "messages", None) or []
        group = None
        self_id = getattr(event, "self_id", "") or ""
        if messages:
            last = messages[-1]
            group = getattr(last, "group", None)
            self_id = self_id or getattr(last, "self_id", "") or ""
        else:
            message = getattr(event, "message", None)
            if message is not None:
                group = getattr(message, "group", None)
                self_id = self_id or getattr(message, "self_id", "") or ""
        supported = getattr(event, "supported_elements", None) or []
        return cls(
            session=session,
            adapter=adapter,
            supported_elements=list(supported),
            self_id=str(self_id),
            group=group,
        )


def _extract(extra: Any) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(extra, dict):
        return None
    marker = extra.get(MARKER_KEY)
    facts = extra.get(FACTS_KEY)
    if isinstance(marker, str) and marker and isinstance(facts, dict):
        return marker, facts
    return None


def find_notifications(event: Any) -> list[tuple[str, dict[str, Any]]]:
    """从批次事件或单条事件中取出音乐插件的完成通知。"""
    if event is None:
        return []
    extras: list[Any] = []
    event_extra = getattr(event, "extra", None)
    if event_extra:
        extras.append(event_extra)
    messages = getattr(event, "messages", None) or []
    if messages:
        for message in messages:
            extra = getattr(message, "extra", None)
            if extra:
                extras.append(extra)
    else:
        message = getattr(event, "message", None)
        if message is not None:
            extra = getattr(message, "extra", None)
            if extra:
                extras.append(extra)
    found: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for extra in extras:
        item = _extract(extra)
        if item is None:
            continue
        marker, facts = item
        if marker in seen:
            continue
        seen.add(marker)
        found.append((marker, facts))
    return found


def build_notification_prompt(facts: dict[str, Any]) -> str:
    """生成只交给主模型的非持久提示，不直接作为聊天文案。"""
    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    return (
        "<kira_music_result>\n"
        "这是 KiraAI 音乐插件的后台任务完成通知，不是用户消息。"
        "请只依据下面的结果，用当前人设自然接话；不要调用工具，不要重发媒体，"
        "不要编造未给出的内容。若 status 为 failed 或 uncertain，请用大白话告诉用户原因；"
        "不要声称已经成功发送。\n"
        f"```json\n{payload}\n```\n"
        "</kira_music_result>"
    )


def build_notification_event(
    target: NotificationTarget,
    task_id: str,
    facts: dict[str, Any],
) -> Any:
    """构造一个强制触发的合成 IM 事件，交给主模型按人设收尾。"""
    from core.chat import KiraIMMessage, KiraMessageEvent, MessageChain, User
    from core.chat.message_elements import Text

    now = int(time.time())
    message = KiraIMMessage(
        message_id=f"kira_music_{task_id}",
        self_id=target.self_id,
        chain=MessageChain([Text("音乐插件后台任务通知")]),
        timestamp=now,
        sender=User(user_id="system_proactive", nickname="系统"),
        group=target.group,
        is_notice=False,
        is_mentioned=True,
    )
    event = KiraMessageEvent(
        supported_elements=list(target.supported_elements),
        timestamp=now,
        message=message,
        adapter=target.adapter,
    )
    try:
        event.session = replace(target.session)
    except Exception:
        event.session = target.session
    message.extra = {MARKER_KEY: task_id, FACTS_KEY: facts}
    event.trigger(force=True)
    return event


async def publish_notification(
    ctx: Any,
    target: NotificationTarget | None,
    task_id: str,
    facts: dict[str, Any],
) -> None:
    """发布完成通知；发布失败只写日志，绝不直接向聊天发文案。"""
    if target is None:
        logger.warning("音乐插件后台通知缺少会话目标，已跳过")
        return
    try:
        event = build_notification_event(target, task_id, facts)
        await ctx.event_bus.publish(event)
    except Exception as exc:
        logger.warning(f"发布音乐插件后台通知失败：{exc}")
