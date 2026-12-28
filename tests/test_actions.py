from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


class FakePlatform:
    name = "netease"
    display_name = "网易云音乐"


class FakePlayer:
    platform = FakePlatform()
    supports_playlist_import = True


class FakeSender:
    def __init__(self, sent=True, error=""):
        self.sent = sent
        self.error = error
        self.song_calls = []
        self.image_calls = []

    def format_candidate_text(self, player, songs):
        lines = [f"【{player.platform.display_name}】"]
        for index, song in enumerate(songs, 1):
            lines.append(f"{index}. {song.name} - {song.artists or ''}")
        return "\n".join(lines)

    async def send_candidate_image(self, sid, event, player, songs):
        self.image_calls.append((sid, player, songs))
        return True

    async def send_song_detailed(self, sid, event, player, song, modes=None):
        self.song_calls.append((sid, event, player, song, modes))
        return self.sent, False, self.error


class FakeTasks:
    def __init__(self):
        self.tasks = []

    def submit(self, coro, name=None):
        task = asyncio.create_task(coro, name=name)
        self.tasks.append(task)
        return task

    async def drain(self):
        if self.tasks:
            await asyncio.gather(*self.tasks)


class FakeService:
    def __init__(self, search_result=None, lyrics_result=None):
        self.search_result = search_result
        self.lyrics_result = lyrics_result
        self.search_calls = []
        self.lyrics_calls = []

    async def search_songs(self, query, **kwargs):
        self.search_calls.append((query, kwargs))
        if isinstance(self.search_result, Exception):
            raise self.search_result
        return self.search_result

    async def find_lyrics(self, query, **kwargs):
        self.lyrics_calls.append((query, kwargs))
        if isinstance(self.lyrics_result, Exception):
            raise self.lyrics_result
        return self.lyrics_result

    def get_player(self, name):
        if name in {"netease", "网易云音乐"}:
            return FakePlayer()
        return None


def make_event(sid="sid-1"):
    message = SimpleNamespace(group=SimpleNamespace(group_id="g1"), self_id="bot-1")
    return SimpleNamespace(
        sid=sid,
        session=SimpleNamespace(adapter_name="qq", session_type="gm", peer_id="g1"),
        adapter=SimpleNamespace(name="qq", platform="qq"),
        messages=[message],
        supported_elements=["text", "record"],
        self_id="bot-1",
    )


def make_song(plugin_import, **overrides):
    data = {
        "id": "s1",
        "source": "netease",
        "name": "歌名",
        "artists": "歌手",
        "duration": 61_000,
        "cover_url": "https://example.com/c.jpg",
        "audio_url": "https://example.com/a.mp3",
    }
    data.update(overrides)
    return plugin_import("core.model").Song(**data)


def make_result(player, songs, best=None, attempted=None, skipped=None):
    return SimpleNamespace(
        player=player,
        songs=songs,
        best_song=best if best is not None else (songs[0] if songs else None),
        attempted_sources=attempted or ["网易云音乐"],
        skipped_trial_sources=skipped or [],
    )


def build_actions(plugin_import, make_config, sender=None, service=None, raw=None, notify=None):
    actions_module = plugin_import("kira.actions")
    candidates = plugin_import("core.candidates").CandidateCache(ttl_seconds=1800)
    tasks = FakeTasks()
    notifications = []

    async def default_notify(target, task_id, facts):
        notifications.append((target, task_id, facts))

    actions = actions_module.MusicActions(
        config=make_config(raw or {}),
        service=service,
        sender=sender,
        candidates=candidates,
        tasks=tasks,
        notify=notify or default_notify,
    )
    return actions, tasks, notifications


def test_search_music_returns_candidates_and_caches_them(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, notifications = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        result = await actions.search_music(make_event(), "歌名", artist="歌手", platform="")
        return result

    text = asyncio.run(scenario())
    assert "【网易云音乐】" in text
    assert "1. 歌名 - 歌手" in text
    assert "候选批次：" in text
    assert "play_music" in text
    assert "send_mode=file" in text
    assert "要语音时传 voice" in text
    assert "只要链接时传 link" in text
    assert "在 QQ 平台上想要音乐卡片时传 card" in text
    assert "候选图片已发送" not in text
    assert sender.image_calls == []
    assert notifications == []
    assert tasks.tasks == []


@pytest.mark.parametrize(
    ("modes", "kwargs", "expected"),
    [
        (["image", "text"], {}, False),
        (["image"], {"show_candidates": False}, False),
        (["image"], {"show_candidates": "false"}, False),
        (["text"], {"show_candidates": True}, False),
        (["image", "text"], {"show_candidates": True}, True),
    ],
)
def test_search_music_image_requires_request_and_config(
    plugin_import, make_config, modes, kwargs, expected
):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, _, _ = build_actions(
        plugin_import,
        make_config,
        sender=sender,
        service=service,
        raw={"search_config": {"select_modes": modes}},
    )

    text = asyncio.run(actions.search_music(make_event(), "歌名", **kwargs))
    batch = actions.candidates.get("sid-1")
    assert batch is not None and batch.selection_id in text
    assert "1. 歌名 - 歌手" in text
    assert ("候选图片已发送" in text) is expected
    assert batch.image_sent is expected
    assert sender.image_calls == ([("sid-1", player, [song])] if expected else [])


def test_search_music_reports_unavailable_platform(plugin_import, make_config):
    service = FakeService(search_result=ValueError("Music source is unavailable: x"))
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        return await actions.search_music(make_event(), "歌名", platform="x")

    text = asyncio.run(scenario())
    assert "音源「x」不可用" in text
    assert "不会自动回退" in text


def test_search_music_reports_empty_result(plugin_import, make_config):
    service = FakeService(search_result=make_result(None, [], best=None, attempted=["A", "B"]))
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        return await actions.search_music(make_event(), "歌名")

    text = asyncio.run(scenario())
    assert "未找到" in text
    assert "A、B" in text


def test_play_music_by_candidate_index_runs_background(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, notifications = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        await actions.search_music(make_event(), "歌名")
        result = await actions.play_music(
            make_event(), candidate_index="1", selection_id=""
        )
        await tasks.drain()
        return result

    text = asyncio.run(scenario())
    assert text.startswith("请求已受理，任务编号：")
    assert "无需重复调用" in text
    assert "已选歌曲：《歌名》 - 歌手（音源：网易云音乐）" in text
    assert "自然带出已选歌曲的歌名和歌手" in text
    assert "不要汇报任务编号或发送过程" in text
    assert "不要声称已经发送成功或承诺结果" in text
    assert len(sender.song_calls) == 1
    assert sender.song_calls[0][3] is song
    assert sender.song_calls[0][4] is None
    target = sender.song_calls[0][1]
    assert target.supported_elements == ["text", "record"]
    assert target.session.adapter_name == "qq"
    assert target.adapter.platform == "qq"
    assert target.group.group_id == "g1"
    assert notifications == []


def test_play_music_file_mode_resends_same_candidate_without_search(
    plugin_import, make_config
):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, notifications = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        await actions.search_music(make_event(), "歌名")
        voice = await actions.play_music(make_event(), candidate_index=1)
        file_result = await actions.play_music(
            make_event(), candidate_index=1, send_mode="file"
        )
        await tasks.drain()
        return voice, file_result

    voice, file_result = asyncio.run(scenario())
    assert voice.startswith("请求已受理，任务编号：")
    assert "无需重复调用" in voice
    assert "已选歌曲：《歌名》 - 歌手（音源：网易云音乐）" in voice
    assert file_result.startswith("请求已受理，任务编号：")
    assert "已选歌曲：《歌名》 - 歌手（音源：网易云音乐）" in file_result
    assert "send_mode" in file_result
    assert "文件" in file_result
    assert len(service.search_calls) == 1
    assert [call[4] for call in sender.song_calls] == [
        None,
        ["file_local", "file_link"],
    ]
    assert notifications == []


@pytest.mark.parametrize(
    ("send_mode", "expected_modes"),
    [
        ("file", ["file_local", "file_link"]),
        ("voice", ["record_local", "record_link"]),
        ("link", ["text"]),
        ("file_local", ["file_local"]),
        ("file_link", ["file_link"]),
        ("record_local", ["record_local"]),
        ("record_link", ["record_link"]),
        ("text", ["text"]),
        ("card", ["card"]),
        ("  CARD  ", ["card"]),
        ("  FILE  ", ["file_local", "file_link"]),
        ("文件", ["file_local", "file_link"]),
        ("语音", ["record_local", "record_link"]),
        ("链接", ["text"]),
        ("卡片", ["card"]),
    ],
)
def test_play_music_send_mode_presets(
    plugin_import, make_config, send_mode, expected_modes
):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, _ = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        await actions.search_music(make_event(), "歌名")
        result = await actions.play_music(
            make_event(), candidate_index=1, send_mode=send_mode
        )
        await tasks.drain()
        return result

    result = asyncio.run(scenario())
    assert result.startswith("请求已受理，任务编号：")
    assert sender.song_calls[0][4] == expected_modes


def test_play_music_rejects_unknown_send_mode_without_search(
    plugin_import, make_config
):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, _ = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        return await actions.play_music(
            make_event(), song_name="歌名", send_mode="bogus"
        )

    result = asyncio.run(scenario())
    assert result.startswith("不支持的发送方式：bogus")
    assert "file（文件）" in result
    assert "card（QQ 音乐卡片）" in result
    assert service.search_calls == []
    assert sender.song_calls == []
    assert tasks.tasks == []


def test_play_music_by_name_uses_search(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, _ = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        result = await actions.play_music(
            make_event(), song_name="歌名", artist="歌手", platform="netease"
        )
        await tasks.drain()
        return result

    text = asyncio.run(scenario())
    assert "请求已受理" in text
    assert "已选歌曲：《歌名》 - 歌手（音源：网易云音乐）" in text
    assert "自然带出已选歌曲的歌名和歌手" in text
    assert service.search_calls[0][1]["fallback"] is False
    assert sender.song_calls[0][3] is song


@pytest.mark.parametrize(
    ("name", "artists", "expected"),
    [
        ("歌名", "", "已选歌曲：《歌名》（音源：网易云音乐）"),
        ("", "", "已选歌曲：未知歌曲（音源：网易云音乐）"),
        ("", "歌手", "已选歌曲：未知歌曲 - 歌手（音源：网易云音乐）"),
    ],
)
def test_play_music_return_handles_missing_song_fields(
    plugin_import, make_config, name, artists, expected
):
    player = FakePlayer()
    song = make_song(plugin_import, name=name, artists=artists)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, tasks, _ = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        result = await actions.play_music(make_event(), song_name="歌名")
        await tasks.drain()
        return result

    text = asyncio.run(scenario())
    assert expected in text
    assert "None" not in text
    assert "《》" not in text


def test_play_music_failure_notifies_model(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender(sent=False, error="boom")
    actions, tasks, notifications = build_actions(
        plugin_import, make_config, sender=sender, service=service
    )

    async def scenario():
        await actions.play_music(make_event(), song_name="歌名")
        await tasks.drain()

    asyncio.run(scenario())
    assert len(notifications) == 1
    target, task_id, facts = notifications[0]
    assert target.session.adapter_name == "qq"
    assert facts["status"] == "failed"
    assert facts["action"] == "play"
    assert facts["error"] == "boom"
    assert facts["platform"] == "网易云音乐"
    assert facts["song"] == "歌名"


def test_play_music_validation_errors(plugin_import, make_config):
    service = FakeService(search_result=make_result(None, [], best=None))
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        return [
            await actions.play_music(make_event()),
            await actions.play_music(
                make_event(), song_name="歌名", candidate_index=1
            ),
            await actions.play_music(make_event(), candidate_index="abc"),
            await actions.play_music(make_event(), candidate_index=True),
            await actions.play_music(make_event(), candidate_index=1),
        ]

    results = asyncio.run(scenario())
    assert results[0] == "请提供 song_name 或 candidate_index。"
    assert "只能提供一个" in results[1]
    assert results[2] == "候选编号必须是整数。"
    assert results[3] == "候选编号必须是整数。"
    assert "没有可用的候选歌曲" in results[4]


def test_get_lyrics_and_listening_room(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import, lyrics="第一行\n第二行")
    service = FakeService(lyrics_result=make_result(player, [song]))
    actions, _, _ = build_actions(
        plugin_import,
        make_config,
        sender=FakeSender(),
        service=service,
        raw={"listening_room_url": "https://example.com/listen"},
    )

    async def scenario():
        lyrics = await actions.get_lyrics(make_event(), "歌名", artist="歌手")
        room = actions.get_listening_room()
        return lyrics, room

    lyrics, room = asyncio.run(scenario())
    assert "音源：网易云音乐" in lyrics
    assert "歌曲：歌名" in lyrics
    assert "歌词：\n第一行\n第二行" in lyrics
    assert room.startswith("听歌房链接：")


def test_get_lyrics_missing_and_unavailable(plugin_import, make_config):
    service = FakeService(lyrics_result=make_result(None, [], best=None, attempted=["A"]))
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        missing = await actions.get_lyrics(make_event(), "歌名")
        empty = await actions.get_lyrics(make_event(), "")
        return missing, empty

    missing, empty = asyncio.run(scenario())
    assert "未找到《歌名》的匹配歌词" in missing
    assert "已尝试音源：A" in missing
    assert empty == "请提供要查询歌词的歌名。"


def test_listening_room_empty(plugin_import, make_config):
    actions, _, _ = build_actions(
        plugin_import,
        make_config,
        sender=FakeSender(),
        service=FakeService(),
        raw={"listening_room_url": ""},
    )
    assert actions.get_listening_room() == "没有配置听歌房链接。"


def test_search_music_reuses_same_candidates_and_image(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import)
    service = FakeService(search_result=make_result(player, [song]))
    sender = FakeSender()
    actions, _, _ = build_actions(
        plugin_import,
        make_config,
        sender=sender,
        service=service,
        raw={"search_config": {"select_modes": ["image", "text"]}},
    )

    async def scenario():
        silent = await actions.search_music(make_event(), "歌名")
        assert sender.image_calls == []
        first = await actions.search_music(make_event(), "歌名", show_candidates=True)
        second = await actions.search_music(make_event(), "歌名", show_candidates=True)
        return silent, first, second

    silent, first, second = asyncio.run(scenario())
    batch = actions.candidates.get("sid-1")
    assert batch is not None
    assert batch.selection_id in silent
    assert "候选图片已发送" in first
    assert "候选图片已经发送过，本次不重复发送" in second
    assert "候选与上次相同，已复用原候选批次" in second
    assert batch.selection_id in first
    assert batch.selection_id in second
    assert len(sender.image_calls) == 1
    assert batch.image_sent is True


def test_search_music_reports_skipped_trial_sources(plugin_import, make_config):
    service = FakeService(
        search_result=make_result(
            None,
            [],
            best=None,
            attempted=["Apple Music", "网易云API版"],
            skipped=["Apple Music"],
        )
    )
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        return await actions.search_music(make_event(), "歌名")

    text = asyncio.run(scenario())
    assert "仅提供试听的音源已跳过：Apple Music" in text
    assert "如需试听请明确指定音源" in text


def test_search_music_notes_trial_match(plugin_import, make_config):
    player = FakePlayer()
    song = make_song(plugin_import, is_trial=True)
    service = FakeService(search_result=make_result(player, [song]))
    actions, _, _ = build_actions(
        plugin_import, make_config, sender=FakeSender(), service=service
    )

    async def scenario():
        return await actions.search_music(make_event(), "歌名")

    text = asyncio.run(scenario())
    assert "当前匹配只有试听片段，发送时会明确说明是试听" in text
