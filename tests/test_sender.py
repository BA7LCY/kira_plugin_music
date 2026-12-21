from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest


class FakeClient:
    def __init__(self, result=None, error=None):
        self.result = result if result is not None else {"status": "ok", "retcode": 0}
        self.error = error
        self.calls = []

    async def send_action(self, action, params):
        self.calls.append((action, params))
        if self.error is not None:
            raise self.error
        return self.result


class FakeAdapter:
    def __init__(self, client=None, error=None):
        self.client = client or FakeClient()
        self.error = error

    def get_client(self):
        if self.error is not None:
            raise self.error
        return self.client


class FakeAdapterManager:
    def __init__(self):
        self.adapters = {}
        self.error = None

    def get_adapter(self, name):
        if self.error is not None:
            raise self.error
        return self.adapters.get(name)


class FakeCtx:
    def __init__(self):
        self.sent = []
        self.ok = True
        self.error = None
        self.err = ""
        self.adapter_mgr = FakeAdapterManager()

    async def send_message_chain(self, sid, chain):
        from core.chat import KiraIMSentResult

        self.sent.append((sid, chain))
        if self.error is not None:
            raise self.error
        return KiraIMSentResult(ok=self.ok, err=self.err)


class FakePlatformCfg:
    quality = "standard"


class FakePlatform:
    name = "netease"
    display_name = "网易云音乐"


class FakePlayer:
    platform = FakePlatform()
    platform_cfg = FakePlatformCfg()

    def __init__(self):
        self.audio_path = None
        self.cover_data = None
        self.download_calls = []
        self.extra_calls = 0
        self.lyrics_calls = 0

    async def fetch_extra(self, song):
        self.extra_calls += 1
        return song

    async def download_audio(self, song, quality=None):
        self.download_calls.append(quality)
        return self.audio_path

    async def download_cover(self, cover_url):
        return self.cover_data

    async def fetch_lyrics(self, song):
        self.lyrics_calls += 1
        return song

    async def resolve_lyrics(self, song):
        self.lyrics_calls += 1
        return song


class FakeStore:
    def __init__(self):
        self.recorded = []

    async def record_play(self, player_name, song):
        self.recorded.append((player_name, song))
        return len(self.recorded)


class FakeService:
    def __init__(self):
        self.store = FakeStore()
        self.comments = []

    async def fetch_comments(self, player, song):
        song.comments = self.comments
        return song


class FakeSongRenderer:
    def __init__(self):
        self.calls = []

    async def render_song_list_image(self, songs, cover_map):
        self.calls.append((songs, cover_map))
        return b"jpeg-bytes"


class FakeLyricsRenderer:
    def __init__(self):
        self.lyrics = None

    def draw_lyrics(self, lyrics):
        self.lyrics = lyrics
        return b"png-bytes"


class FakeConfig:
    def __init__(self, modes=None, comments=False, lyrics=False):
        self.send_config = SimpleNamespace(
            send_modes=modes or ["text"],
            enable_comments=comments,
            enable_lyrics=lyrics,
        )


class FakeEvent:
    def __init__(self, supported, session=None, adapter=None, group=None):
        self.supported_elements = supported
        self.session = session
        self.adapter = adapter
        self.group = group


def make_card_event(platform="QQ", session_type="gm", peer_id="123456"):
    return FakeEvent(
        ["text"],
        session=SimpleNamespace(
            adapter_name="qq", session_type=session_type, peer_id=peer_id
        ),
        adapter=SimpleNamespace(name="qq", platform=platform),
        group=SimpleNamespace(group_id=peer_id) if session_type == "gm" else None,
    )


def build_sender(plugin_import, monkeypatch, modes=None, comments=False, lyrics=False):
    sender_module = plugin_import("kira.sender")
    ctx = FakeCtx()
    config = FakeConfig(modes=modes, comments=comments, lyrics=lyrics)
    service = FakeService()
    song_renderer = FakeSongRenderer()
    lyrics_renderer = FakeLyricsRenderer()
    sender = sender_module.MusicSender(
        ctx, config, service, lyrics_renderer, song_renderer
    )
    return sender, ctx, service, song_renderer, lyrics_renderer


def make_song(plugin_import, **overrides):
    song_cls = plugin_import("core.model").Song
    data = {
        "id": "1",
        "name": "歌名",
        "artists": "歌手",
        "duration": 61_000,
        "audio_url": "https://example.com/a.mp3",
        "cover_url": "https://example.com/c.jpg",
    }
    data.update(overrides)
    return song_cls(**data)


def test_send_song_falls_back_to_text_when_record_unsupported(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_local", "text"]
    )
    player = FakePlayer()
    player.audio_path = Path("should-not-be-used.mp3")
    song = make_song(plugin_import)
    event = FakeEvent(["text"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert player.download_calls == []
    assert len(ctx.sent) == 1
    sid, chain = ctx.sent[0]
    assert sid == "sid"
    assert len(chain.message_list) == 1
    element = chain.message_list[0]
    assert type(element).__name__ == "Text"
    assert element.text == song.audio_url
    assert service.store.recorded == [("netease", song)]


def test_send_song_uses_record_local_when_supported(plugin_import, kira_root, monkeypatch, tmp_path):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_local", "text"]
    )
    audio_path = tmp_path / "song.mp3"
    audio_path.write_bytes(b"audio")
    player = FakePlayer()
    player.audio_path = audio_path
    song = make_song(plugin_import)
    event = FakeEvent(["record"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert player.download_calls == ["standard"]
    assert len(ctx.sent) == 1
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "Record"
    assert element.record == str(audio_path.resolve())
    assert service.store.recorded[0][0] == "netease"


def test_send_song_file_link_uses_file_element(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["file_link"]
    )
    player = FakePlayer()
    song = make_song(plugin_import)
    event = FakeEvent(["file"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert player.download_calls == []
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "File"
    assert element.file == song.audio_url
    assert element.name == "歌名_歌手.mp3"
    assert service.store.recorded == [("netease", song)]


def test_send_song_file_local_uses_file_element(
    plugin_import, kira_root, monkeypatch, tmp_path
):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["file_local"]
    )
    audio_path = tmp_path / "song.mp3"
    audio_path.write_bytes(b"audio")
    player = FakePlayer()
    player.audio_path = audio_path
    song = make_song(plugin_import)
    event = FakeEvent(["file"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert player.download_calls == ["standard"]
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "File"
    assert element.file == str(audio_path.resolve())
    assert element.name == "歌名_歌手.mp3"
    assert service.store.recorded[0][0] == "netease"


def test_send_song_file_local_falls_back_to_file_link(
    plugin_import, kira_root, monkeypatch
):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["file_local", "file_link"]
    )
    player = FakePlayer()
    song = make_song(plugin_import)
    event = FakeEvent(["file"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert player.download_calls == ["standard"]
    assert len(ctx.sent) == 1
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "File"
    assert element.file == song.audio_url
    assert element.name == "歌名_歌手.mp3"


def test_send_song_file_modes_fail_when_file_unsupported(
    plugin_import, kira_root, monkeypatch
):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["file_local", "file_link"]
    )
    player = FakePlayer()
    player.audio_path = Path("should-not-be-used.mp3")
    song = make_song(plugin_import)
    event = FakeEvent(["text"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (
        False,
        False,
        "所有发送方式都失败，或当前适配器不支持这些消息元素",
    )
    assert ctx.sent == []
    assert player.download_calls == []
    assert service.store.recorded == []


def test_send_song_without_audio_returns_failure(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_link"]
    )
    player = FakePlayer()
    song = make_song(plugin_import, audio_url=None)
    event = FakeEvent(["record"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    assert asyncio.run(scenario()) == (False, False, "没有可用的音频地址")
    assert ctx.sent == []
    assert service.store.recorded == []


def test_send_song_all_modes_unsupported(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_link"]
    )
    player = FakePlayer()
    song = make_song(plugin_import)
    event = FakeEvent(["text"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (
        False,
        False,
        "所有发送方式都失败，或当前适配器不支持这些消息元素",
    )
    assert ctx.sent == []
    assert service.store.recorded == []


def test_send_song_rejected_send_result_is_failure(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["text"]
    )
    ctx.ok = False
    ctx.err = "rejected"
    player = FakePlayer()
    song = make_song(plugin_import)
    event = FakeEvent(["text"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result[0] is False
    assert result[2] == "所有发送方式都失败，或当前适配器不支持这些消息元素"
    assert service.store.recorded == []


def test_candidate_image_uses_data_url(plugin_import, kira_root, monkeypatch):
    sender, ctx, _, song_renderer, _ = build_sender(plugin_import, monkeypatch)
    player = FakePlayer()
    song = make_song(plugin_import, cover_url=None)
    event = FakeEvent(["img"])

    async def scenario():
        return await sender.send_candidate_image("sid", event, player, [song])

    assert asyncio.run(scenario()) is True
    assert len(ctx.sent) == 1
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "Image"
    assert element.image.startswith("data:image/jpeg;base64,")
    assert element.mime == "image/jpeg"
    assert len(song_renderer.calls) == 1
    assert song_renderer.calls[0][0][0] is song


def test_candidate_image_rejected_when_img_unsupported(plugin_import, kira_root, monkeypatch):
    sender, ctx, _, song_renderer, _ = build_sender(plugin_import, monkeypatch)
    player = FakePlayer()
    song = make_song(plugin_import)
    event = FakeEvent(["text"])

    async def scenario():
        return await sender.send_candidate_image("sid", event, player, [song])

    assert asyncio.run(scenario()) is False
    assert ctx.sent == []
    assert song_renderer.calls == []


def test_lyrics_image_renders_png(plugin_import, kira_root, monkeypatch):
    sender, ctx, _, _, lyrics_renderer = build_sender(plugin_import, monkeypatch)
    player = FakePlayer()
    song = make_song(plugin_import, lyrics="第一行\n第二行")
    event = FakeEvent(["img"])

    async def scenario():
        return await sender.send_lyrics_image("sid", event, player, song)

    assert asyncio.run(scenario()) is True
    assert lyrics_renderer.lyrics == "第一行\n第二行"
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "Image"
    assert element.image.startswith("data:image/png;base64,")
    assert element.mime == "image/png"


def test_send_audio_validation_and_sending(plugin_import, kira_root, monkeypatch, tmp_path):
    sender, ctx, _, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_local", "text"]
    )
    event = FakeEvent(["record"])

    async def invalid_scenarios():
        with pytest.raises(ValueError, match="A local audio path or public URL is required"):
            await sender.send_audio("sid", event)
        with pytest.raises(ValueError, match="Audio file does not exist"):
            await sender.send_audio("sid", event, path=tmp_path / "missing.mp3")

    asyncio.run(invalid_scenarios())

    audio_path = tmp_path / "local.mp3"
    audio_path.write_bytes(b"audio")

    async def valid_scenario():
        return await sender.send_audio(
            "sid", event, path=audio_path, name="歌名", artist="歌手"
        )

    assert asyncio.run(valid_scenario()) is True
    assert len(ctx.sent) == 1
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "Record"
    assert element.record == str(audio_path.resolve())


def test_candidate_text_marks_trial_songs(plugin_import, kira_root, monkeypatch):
    sender, _, _, _, _ = build_sender(plugin_import, monkeypatch)
    player = FakePlayer()
    trial = make_song(plugin_import, is_trial=True)
    normal = make_song(plugin_import, id="2", name="正常", is_trial=False)

    text = sender.format_candidate_text(player, [trial, normal])

    assert "1. 歌名 - 歌手" in text
    assert "（试听）" in text
    assert "带“试听”的候选只提供试听片段，并非完整版。" in text
    assert sender.format_candidate_text(player, [normal]).count("（试听）") == 0


def test_send_song_trial_prepends_notice(plugin_import, kira_root, monkeypatch):
    sender_module = plugin_import("kira.sender")
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["record_link"]
    )
    player = FakePlayer()
    song = make_song(plugin_import, is_trial=True)
    event = FakeEvent(["record"])

    async def scenario():
        return await sender.send_song_detailed("sid", event, player, song)

    result = asyncio.run(scenario())
    assert result == (True, False, "")
    assert len(ctx.sent) == 1
    elements = ctx.sent[0][1].message_list
    assert len(elements) == 2
    assert type(elements[0]).__name__ == "Text"
    assert elements[0].text == sender_module.TRIAL_NOTICE
    assert type(elements[1]).__name__ == "Record"
    assert elements[1].record == song.audio_url
    assert service.store.recorded == [("netease", song)]


@pytest.mark.parametrize(
    ("source", "card_type", "song_id", "note", "expected_type", "expected_id"),
    [
        ("qqmusic", "qq", "102065756", "003OUlho2HcRHC", "qq", "003OUlho2HcRHC"),
        ("xunhuisi", "qq", "004abc", "", "qq", "004abc"),
        ("netease", "163", "123", "", "163", "123"),
        ("netease_api", "163", "456", "试听提示", "163", "456"),
        ("kugou", "kugou", "HASH1", "", "kugou", "HASH1"),
        ("kugou_api", "kugou", "HASH2", "", "kugou", "HASH2"),
        ("kuwo", "kuwo", "789", "", "kuwo", "789"),
    ],
)
def test_send_card_maps_source_ids(
    plugin_import,
    kira_root,
    monkeypatch,
    source,
    card_type,
    song_id,
    note,
    expected_type,
    expected_id,
):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card"]
    )
    client = FakeClient()
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source=source,
        card_type=card_type,
        id=song_id,
        note=note,
        audio_url=None,
        cover_url=None,
        is_trial=True,
    )
    event = make_card_event("QQ", "dm", "user-1")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert player.extra_calls == 0
    assert ctx.sent == []
    assert service.store.recorded == [("netease", song)]
    assert client.calls == [
        (
            "send_msg",
            {
                "message": [
                    {
                        "type": "music",
                        "data": {"type": expected_type, "id": expected_id},
                    }
                ],
                "user_id": "user-1",
            },
        )
    ]


def test_send_card_group_payload(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card"]
    )
    client = FakeClient()
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="netease",
        card_type="163",
        id="123",
        audio_url=None,
        cover_url=None,
    )
    event = make_card_event("QQ", "gm", "654321")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert client.calls == [
        (
            "send_msg",
            {
                "message": [
                    {"type": "music", "data": {"type": "163", "id": "123"}}
                ],
                "group_id": "654321",
            },
        )
    ]


def test_send_card_failure_falls_back_to_text(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card", "text"]
    )
    client = FakeClient(result={"status": "failed", "retcode": 100})
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="netease",
        card_type="163",
        id="123",
    )
    event = make_card_event("QQ", "gm", "123456")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert len(client.calls) == 1
    assert len(ctx.sent) == 1
    element = ctx.sent[0][1].message_list[0]
    assert type(element).__name__ == "Text"
    assert element.text == song.audio_url


def test_send_card_skips_non_qq_platform(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card", "text"]
    )
    client = FakeClient()
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="netease",
        card_type="163",
        id="123",
    )
    event = make_card_event("Telegram", "dm", "user-1")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert client.calls == []
    assert len(ctx.sent) == 1
    assert type(ctx.sent[0][1].message_list[0]).__name__ == "Text"


def test_send_card_skips_unsupported_source(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card", "text"]
    )
    client = FakeClient()
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="soda",
        card_type="qq",
        id="soda-track",
    )
    event = make_card_event("QQ", "gm", "123456")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert client.calls == []
    assert len(ctx.sent) == 1


def test_send_card_missing_adapter_falls_back(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card", "text"]
    )
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="netease",
        card_type="163",
        id="123",
    )
    event = make_card_event("QQ", "gm", "123456")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (True, False, "")
    assert len(ctx.sent) == 1


def test_send_card_only_failure_returns_error(plugin_import, kira_root, monkeypatch):
    sender, ctx, service, _, _ = build_sender(
        plugin_import, monkeypatch, modes=["card"]
    )
    client = FakeClient(error=RuntimeError("not connected"))
    ctx.adapter_mgr.adapters["qq"] = FakeAdapter(client=client)
    player = FakePlayer()
    song = make_song(
        plugin_import,
        source="netease",
        card_type="163",
        id="123",
        audio_url=None,
        cover_url=None,
        is_trial=True,
    )
    event = make_card_event("QQ", "gm", "123456")

    result = asyncio.run(sender.send_song_detailed("sid", event, player, song))
    assert result == (
        False,
        False,
        "所有发送方式都失败，或当前适配器不支持这些消息元素",
    )
    assert len(client.calls) == 1
    assert ctx.sent == []
    assert player.extra_calls == 0
    assert service.store.recorded == []
