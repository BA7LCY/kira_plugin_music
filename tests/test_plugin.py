from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ID = "kira_plugin_music"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]


class FakeCtx:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.sent = []
        self.published = []
        self.event_bus = SimpleNamespace(publish=self._publish)

    def get_plugin_data_dir(self):
        return self.data_dir

    async def _publish(self, event):
        self.published.append(event)

    async def send_message_chain(self, sid, chain):
        from core.chat import KiraIMSentResult

        self.sent.append((sid, chain))
        return KiraIMSentResult(ok=True, message_id="m1")


class FakeToolCall:
    def __init__(self, event):
        self.event = event
        self.result = None

    def set_result(self, result):
        self.result = result


class FakeWeb:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        async def handler(*args):
            self.calls.append((name, args))
            return name

        return handler


def test_import_registers_tools_page_apis_and_hooks(plugin_import):
    main = plugin_import("main")
    from core.plugin import registry
    from core.plugin.handlers import EventType

    assert hasattr(main, "MusicPlugin")
    comp = registry._plugin_components[PLUGIN_ID]
    assert set(comp.tools) == {
        "search_music",
        "play_music",
        "get_lyrics",
        "get_listening_room",
    }
    for tool_name in (
        "search_music",
        "play_music",
        "get_lyrics",
        "get_listening_room",
    ):
        # Official KiraAI 3.5.2 does not support per-tool timeouts.
        assert comp.tools[tool_name].get("timeout") is None
    search_params = comp.tools["search_music"]["parameters"]
    assert search_params["required"] == ["song_name"]
    show = search_params["properties"]["show_candidates"]
    assert show["type"] == "boolean"
    assert show["default"] is False
    assert comp.tools["play_music"]["parameters"]["required"] == []
    assert (
        comp.tools["play_music"]["parameters"]["properties"]["candidate_index"]["type"]
        == "integer"
    )
    play_props = comp.tools["play_music"]["parameters"]["properties"]
    assert play_props["send_mode"]["type"] == "string"
    assert "file" in play_props["send_mode"]["description"]
    assert "card=QQ 音乐卡片" in play_props["send_mode"]["description"]
    search_desc = comp.tools["search_music"]["description"]
    assert "普通点歌" in search_desc and "play_music" in search_desc
    assert "show_candidates=true" in search_desc
    assert comp.tools["play_music"]["description"] == (
        "点歌或播放请求直接调用本工具；按歌名（可附歌手、音源）搜索并发送最匹配的一首。"
        "不要先调用 search_music。"
    )
    assert comp.tools["get_lyrics"]["parameters"]["required"] == ["song_name"]

    assert len(comp.pages) == 1
    page = comp.pages[0]
    assert page["route"] == "/music"
    assert page["auth"] is True
    assert page["returns_plugin_page"] is True
    assert page["menu"].label == {"zh": "聚合点歌", "en": "Music"}
    assert page["menu"].icon == "Headset"

    routes = {(route["method"], route["path"]) for route in comp.api_routes}
    expected = {
        ("GET", "/sources"),
        ("GET", "/logins"),
        ("POST", "/logins/{platform}"),
        ("POST", "/search"),
        ("POST", "/play"),
        ("POST", "/lyrics"),
        ("GET", "/favorites"),
        ("POST", "/favorites"),
        ("GET", "/history"),
        ("POST", "/history"),
        ("POST", "/history/clear"),
        ("GET", "/history/random"),
        ("POST", "/history/{song_id}/delete"),
        ("GET", "/playlists"),
        ("POST", "/playlists"),
        ("POST", "/playlists/import"),
        ("GET", "/playlists/{playlist_id}"),
        ("POST", "/playlists/{playlist_id}/rename"),
        ("POST", "/playlists/{playlist_id}/delete"),
        ("GET", "/playlists/{playlist_id}/songs"),
        ("POST", "/playlists/{playlist_id}/songs"),
        ("POST", "/playlists/{playlist_id}/songs/{song_id}/remove"),
        ("POST", "/playlists/{playlist_id}/order"),
    }
    assert routes == expected
    assert all(route["auth"] is True for route in comp.api_routes)

    hooks = {(hook.handler.__name__, hook.event_type) for hook in comp.hooks}
    assert hooks == {
        ("hook_llm_request", EventType.ON_LLM_REQUEST),
        ("hook_tool_call", EventType.ON_TOOL_CALL),
    }
    assert not comp.tags
    assert not comp.static_dirs
    assert not comp.widgets


def test_api_annotations_resolve_and_match_path_parameters(plugin_import):
    import inspect
    import re
    import typing

    from fastapi import Request

    plugin_import("main")
    from core.plugin import registry

    comp = registry._plugin_components[PLUGIN_ID]
    for route in comp.api_routes:
        func = route["func"]
        hints = typing.get_type_hints(func, globalns=func.__globals__)
        sig = inspect.signature(func)
        assert all(not isinstance(value, str) for value in hints.values())
        path_params = set(re.findall(r"{([^}]+)}", route["path"]))
        for name in path_params:
            assert name in sig.parameters, (route["path"], name)
            assert hints.get(name) is str, (route["path"], name)
        for name, annotation in hints.items():
            if name == "return" or name in path_params:
                continue
            assert name == "request", (route["path"], name)
            assert annotation is Request, (route["path"], name)


def test_initialize_and_terminate_are_reentrant(plugin_import, tmp_path):
    main = plugin_import("main")
    ctx = FakeCtx(tmp_path / "plugin_data")
    plugin = main.MusicPlugin(ctx, {})

    async def scenario():
        page = plugin.page_music()
        assert page.source_value == "./web/music"
        await plugin.initialize()
        assert plugin._config is not None
        assert plugin._music_service is not None
        assert plugin._actions is not None
        assert plugin._web is not None
        assert plugin._temp_cleaner is not None
        assert (tmp_path / "plugin_data").is_dir()
        assert (tmp_path / "plugin_data" / "music.db").is_file()
        await plugin.terminate()
        assert plugin._actions is None
        assert plugin._web is None
        assert plugin._music_service is None
        assert plugin._temp_cleaner is None
        await plugin.terminate()

    asyncio.run(scenario())


def test_startup_cleans_expired_temp_audio(plugin_import, tmp_path):
    main = plugin_import("main")
    data_dir = tmp_path / "plugin_data"
    temp_dir = data_dir / "temp"
    temp_dir.mkdir(parents=True)
    expired = temp_dir / "expired.mp3"
    expired.write_bytes(b"old")
    old_stamp = time.time() - 73 * 3600
    os.utime(expired, (old_stamp, old_stamp))
    fresh = temp_dir / "fresh.mp3"
    fresh.write_bytes(b"new")
    plugin = main.MusicPlugin(FakeCtx(data_dir), {})

    async def scenario():
        await plugin.initialize()
        try:
            assert not expired.exists()
            assert fresh.exists()
            assert any(
                task.get_name() == "music_temp_cleanup"
                for task in plugin._tasks._tasks
            )
        finally:
            await plugin.terminate()

    asyncio.run(scenario())


def test_disabled_temp_cleanup_keeps_files(plugin_import, tmp_path):
    main = plugin_import("main")
    data_dir = tmp_path / "plugin_data"
    temp_dir = data_dir / "temp"
    temp_dir.mkdir(parents=True)
    expired = temp_dir / "expired.mp3"
    expired.write_bytes(b"old")
    old_stamp = time.time() - 73 * 3600
    os.utime(expired, (old_stamp, old_stamp))
    plugin = main.MusicPlugin(
        FakeCtx(data_dir), {"send_config": {"temp_ttl_hours": 0}}
    )

    async def scenario():
        await plugin.initialize()
        try:
            assert expired.exists()
            assert all(
                task.get_name() != "music_temp_cleanup"
                for task in plugin._tasks._tasks
            )
        finally:
            await plugin.terminate()

    asyncio.run(scenario())


def test_tools_before_initialize(plugin_import, tmp_path):
    main = plugin_import("main")
    plugin = main.MusicPlugin(FakeCtx(tmp_path / "plugin_data"), {})

    async def scenario():
        event = SimpleNamespace()
        assert await plugin.tool_search_music(event, "歌名") == "音乐插件尚未初始化。"
        assert await plugin.tool_play_music(event) == "音乐插件尚未初始化。"
        assert await plugin.tool_get_lyrics(event, "歌名") == "音乐插件尚未初始化。"
        assert await plugin.tool_get_listening_room(event) == "音乐插件尚未初始化。"

    asyncio.run(scenario())


def test_tools_delegate_to_actions(plugin_import, tmp_path):
    main = plugin_import("main")
    plugin = main.MusicPlugin(FakeCtx(tmp_path / "plugin_data"), {})
    calls = []

    class FakeActions:
        async def search_music(
            self, event, song_name, artist="", platform="", show_candidates=False
        ):
            calls.append(("search_music", song_name, artist, platform, show_candidates))
            return "search-result"

        async def play_music(
            self,
            event,
            song_name="",
            artist="",
            platform="",
            candidate_index=None,
            selection_id="",
            send_mode="",
        ):
            calls.append(
                (
                    "play_music",
                    song_name,
                    artist,
                    platform,
                    candidate_index,
                    selection_id,
                    send_mode,
                )
            )
            return "play-result"

        async def get_lyrics(self, event, song_name, artist="", platform=""):
            calls.append(("get_lyrics", song_name, artist, platform))
            return "lyrics-result"

        def get_listening_room(self):
            calls.append(("get_listening_room",))
            return "room-result"

    plugin._actions = FakeActions()
    event = SimpleNamespace()

    async def scenario():
        assert (
            await plugin.tool_search_music(event, "晴天", artist="周杰伦", platform="qq")
            == "search-result"
        )
        assert (
            await plugin.tool_search_music(event, "晴天", show_candidates=True)
            == "search-result"
        )
        assert (
            await plugin.tool_play_music(
                event,
                song_name="晴天",
                candidate_index=2,
                selection_id="abc",
                send_mode="file",
            )
            == "play-result"
        )
        assert (
            await plugin.tool_get_lyrics(event, "晴天", artist="周杰伦")
            == "lyrics-result"
        )
        assert await plugin.tool_get_listening_room(event) == "room-result"

    asyncio.run(scenario())
    assert calls == [
        ("search_music", "晴天", "周杰伦", "qq", False),
        ("search_music", "晴天", "", "", True),
        ("play_music", "晴天", "", "", 2, "abc", "file"),
        ("get_lyrics", "晴天", "周杰伦", ""),
        ("get_listening_room",),
    ]


def test_api_wrappers_delegate(plugin_import, tmp_path):
    main = plugin_import("main")
    plugin = main.MusicPlugin(FakeCtx(tmp_path / "plugin_data"), {})
    web = FakeWeb()
    plugin._web = web
    request = object()

    async def scenario():
        assert await plugin.api_sources() == "list_sources"
        assert await plugin.api_logins() == "list_logins"
        assert await plugin.api_start_login("qqmusic") == "start_login"
        assert await plugin.api_search(request) == "search"
        assert await plugin.api_play(request) == "play"
        assert await plugin.api_lyrics(request) == "lyrics"
        assert await plugin.api_favorites(request) == "list_favorites"
        assert await plugin.api_set_favorite(request) == "set_favorite"
        assert await plugin.api_history(request) == "list_history"
        assert await plugin.api_record_play(request) == "record_play"
        assert await plugin.api_clear_history() == "clear_history"
        assert await plugin.api_random_history(request) == "random_history"
        assert await plugin.api_delete_history("5") == "delete_history"
        assert await plugin.api_playlists(request) == "list_playlists"
        assert await plugin.api_create_playlist(request) == "create_playlist"
        assert await plugin.api_import_playlist(request) == "import_playlist"
        assert await plugin.api_get_playlist("5") == "get_playlist"
        assert await plugin.api_rename_playlist("5", request) == "rename_playlist"
        assert await plugin.api_delete_playlist("5") == "delete_playlist"
        assert await plugin.api_playlist_songs("5", request) == "list_playlist_songs"
        assert (
            await plugin.api_add_playlist_song("5", request) == "add_playlist_song"
        )
        assert (
            await plugin.api_remove_playlist_song("5", "7") == "remove_playlist_song"
        )
        assert await plugin.api_reorder_playlist("5", request) == "reorder_playlist_songs"

    asyncio.run(scenario())
    assert len(web.calls) == 23

    plugin._web = None
    with pytest.raises(RuntimeError, match="音乐插件尚未初始化"):
        asyncio.run(plugin.api_sources())


def test_notification_hooks_inject_prompt_once_and_guard_tools(plugin_import, tmp_path):
    main = plugin_import("main")
    plugin = main.MusicPlugin(FakeCtx(tmp_path / "plugin_data"), {})
    plugin._actions = object()
    from kira_music_plugin.kira.notifications import (
        FACTS_KEY,
        MARKER_KEY,
        TOOL_GUARD_TEXT,
        build_notification_prompt,
    )

    facts = {
        "task_id": "t1",
        "status": "failed",
        "action": "play",
        "song": "晴天",
        "artists": "周杰伦",
        "error": "所有发送方式都失败",
    }
    event = SimpleNamespace(
        extra={MARKER_KEY: "t1", FACTS_KEY: facts},
        messages=[],
    )
    req = SimpleNamespace(user_prompt=[])

    async def scenario():
        await plugin.hook_llm_request(event, req, None)
        assert len(req.user_prompt) == 1
        prompt = req.user_prompt[0]
        assert prompt.name == "kira_music_result"
        assert prompt.source == PLUGIN_ID
        assert prompt.persist is False
        assert prompt.content == build_notification_prompt(facts)
        await plugin.hook_llm_request(event, req, None)
        assert len(req.user_prompt) == 1

        call = FakeToolCall(event)
        await plugin.hook_tool_call(call)
        assert call.result == TOOL_GUARD_TEXT

        plain = FakeToolCall(SimpleNamespace(extra={}, messages=[]))
        await plugin.hook_tool_call(plain)
        assert plain.result is None

        plugin._actions = None
        empty_req = SimpleNamespace(user_prompt=[])
        await plugin.hook_llm_request(event, empty_req, None)
        assert empty_req.user_prompt == []

    asyncio.run(scenario())


def test_manifest_and_schema_are_consistent():
    manifest = json.loads((PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))
    schema = json.loads((PLUGIN_ROOT / "schema.json").read_text(encoding="utf-8"))

    assert manifest["plugin_id"] == PLUGIN_ID == PLUGIN_ROOT.name
    assert manifest["display_name"] == "聚合点歌"
    assert manifest["version"] == "1.0.2"
    assert manifest["author"] == "BA7LCY"
    assert manifest["repo"] == "https://github.com/BA7LCY/kira_plugin_music"
    assert manifest["icon"] == "logo.png"
    assert (PLUGIN_ROOT / "logo.png").is_file()
    assert schema["listening_room_url"]["default"] == ""
    assert manifest["core_version"].startswith(">=")
    assert isinstance(manifest["tags"], list) and manifest["tags"]
    assert {"zh", "en"} <= set(manifest["locales"])
    for locale in ("zh", "en"):
        assert manifest["locales"][locale]["display_name"].strip()
        assert manifest["locales"][locale]["description"].strip()

    platforms = [
        "netease",
        "netease_api",
        "kuwo",
        "qqmusic",
        "kugou",
        "kugou_api",
        "soda",
        "txqq",
        "hgovo",
        "neko",
        "xunhuisi",
        "apple",
        "subsonic",
    ]
    for name in platforms:
        section = schema[name]
        assert section["type"] == "section"
        fields = section["fields"]
        assert {"priority", "enable"} <= set(fields)
        assert "trigger_words" not in fields
        assert fields["priority"]["type"] == "integer"
        assert fields["enable"]["type"] == "switch"

    search = schema["search_config"]["fields"]
    assert set(search) == {
        "song_limit",
        "select_modes",
        "cards_per_row",
        "candidate_ttl_minutes",
    }
    assert search["select_modes"]["default"] == ["text"]
    assert search["select_modes"]["type"] == "multi_select"
    assert search["candidate_ttl_minutes"]["default"] == 30
    assert search["song_limit"]["default"] == 5

    send = schema["send_config"]["fields"]
    assert set(send) == {
        "send_modes",
        "enable_comments",
        "enable_lyrics",
        "temp_ttl_hours",
    }
    assert send["temp_ttl_hours"]["type"] == "integer"
    assert send["temp_ttl_hours"]["default"] == 72
    assert "0-8760" in send["temp_ttl_hours"]["hint"]
    assert "默认 72" in send["temp_ttl_hours"]["hint"]
    assert send["send_modes"]["type"] == "multi_select"
    assert "send_mode" in send["send_modes"]["hint"]
    assert send["send_modes"]["default"] == [
        "record_local",
        "record_link",
        "file_local",
        "file_link",
        "text",
    ]
    assert "record_local" in send["send_modes"]["default"]
    assert "text" in send["send_modes"]["default"]
    assert "card" in send["send_modes"]["options"]
    assert "card" not in send["send_modes"]["default"]
    assert "native_card" not in send["send_modes"]["options"]
    assert "ark_card" not in send["send_modes"]["options"]

    forbidden = {
        "trigger_words",
        "ark_key",
        "button_platforms",
        "record_unsupported",
        "file_unsupported",
        "onebot_direct_audio",
        "return_play_song_result",
        "recall_select",
    }

    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in forbidden:
                    raise AssertionError(f"schema still contains {key}")
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(schema)


def test_requirements_and_web_assets():
    requirements = (PLUGIN_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "mutagen>=1.47" in requirements
    assert "aiofiles>=25.1.0" in requirements
    assert "astrbot" not in requirements.lower()

    index = (PLUGIN_ROOT / "web" / "music" / "index.html").read_text(encoding="utf-8")
    shim_pos = index.find("kira-bridge-shim.js")
    app_pos = index.find("./app.js")
    assert shim_pos != -1 and app_pos != -1 and shim_pos < app_pos
    scripts = [
        path
        for path in (PLUGIN_ROOT / "web" / "music").glob("*.js")
        if path.name != "kira-bridge-shim.js"
    ]
    assert len(scripts) >= 5
    for path in (PLUGIN_ROOT / "web" / "music").glob("*.js"):
        text = path.read_text(encoding="utf-8")
        assert "AstrBotPluginView" not in text, f"{path} still uses the AstrBot bridge"
    assert (PLUGIN_ROOT / "web" / "music" / "i18n" / "zh-CN.json").is_file()
    assert (PLUGIN_ROOT / "web" / "music" / "i18n" / "en-US.json").is_file()


def test_webui_about_login_and_i18n():
    index = (PLUGIN_ROOT / "web" / "music" / "index.html").read_text(encoding="utf-8")
    assert 'id="login-management"' in index
    assert 'data-icon="login"' not in index
    assert ">登录</button>" in index

    about = (PLUGIN_ROOT / "web" / "music" / "about-dialog.js").read_text(
        encoding="utf-8"
    )
    assert 't("projectName")' in about
    assert "https://github.com/BA7LCY/kira_plugin_music" in about
    assert "https://github.com/BA7LCY" in about
    assert "https://github.com/Zhalslar" not in about
    assert "https://github.com/Zhalstar" not in about
    assert "astrbot_plugin_music" not in about

    styles = (PLUGIN_ROOT / "web" / "music" / "style.css").read_text(encoding="utf-8")
    assert ".about-plain-item" in styles

    for locale, login_text, role_text in (
        ("zh-CN", "登录", "原作者"),
        ("en-US", "Sign in", "Original author"),
    ):
        data = json.loads(
            (PLUGIN_ROOT / "web" / "music" / "i18n" / f"{locale}.json").read_text(
                encoding="utf-8"
            )
        )
        music = data["views"]["music"]
        assert music["login"] == login_text
        assert music["projectName"].strip()
        assert "BA7LCY" in music["maintainer"]
        assert "Zhalslar" not in music["maintainer"]
        assert music["maintainerRole"] == role_text


def test_business_core_does_not_import_astrbot_or_kira():
    plugin_sources = [PLUGIN_ROOT / "main.py", *PLUGIN_ROOT.joinpath("kira").glob("*.py")]
    for path in plugin_sources:
        text = path.read_text(encoding="utf-8")
        assert "astrbot" not in text.lower(), f"{path} still mentions AstrBot"
    for path in PLUGIN_ROOT.joinpath("core").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "astrbot" not in text.lower(), f"{path} still mentions AstrBot"
        for forbidden in ("from core.plugin", "import core.plugin", "from core.chat", "import core.chat"):
            assert forbidden not in text, f"{path} imports KiraAI runtime: {forbidden}"


def test_readme_documents_tools_and_install():
    readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    for tool in ("search_music", "play_music", "get_lyrics", "get_listening_room"):
        assert tool in readme
    assert "13" in readme
    assert "aiofiles" in readme
    assert "WebUI" in readme
    assert "1.0.2" in readme
    assert "已选歌曲" in readme
    assert "temp_ttl_hours" in readme
    assert "send_mode=file" in readme
    assert "QQ 音乐卡片" in readme
    assert "来一首《K歌之王》" in readme
    assert "搜一下《K歌之王》有哪些版本" in readme
    assert "真实 QQ 群聊/私聊里的文件上传尚未做端到端实测" in readme


def test_readme_follows_reference_layout():
    readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    headings = (
        "## 30 秒上手",
        "## 怎么用",
        "## 配置速查",
        "## 注意事项",
        "## 常见问题",
        "## 开发与测试",
        "## 来源与许可",
    )
    positions = [readme.index(heading) for heading in headings]
    assert positions == sorted(positions)

    warnings = (
        "> [!WARNING]\n> 本插件所有文件内容由 AI 编写，作者主要负责架构设计和上游插件聚合。",
        "> [!WARNING]\n> 本插件和文档由 AI 生成，内容仅供参考，请仔细甄别。",
    )
    assert readme.count("> [!WARNING]") == len(warnings)
    for warning in warnings:
        assert warning in readme
    assert readme.index(warnings[0]) < readme.index(headings[0])

    assert "# 聚合点歌" in readme
    assert "version-1.0.2-4e9a06" in readme
    assert "KiraAI-%E2%89%A53.5.2" in readme
    assert "Python-3.10%2B" in readme
    for target in (
        "30 秒上手",
        "怎么用",
        "配置速查",
        "注意事项",
        "常见问题",
        "开发与测试",
        "来源与许可",
    ):
        assert f"[{target}](#{target.replace(' ', '-')})" in readme


def test_listening_room_docs_have_no_legacy_link():
    for name in ("schema.json", "README.md", "CHANGELOG.md"):
        text = (PLUGIN_ROOT / name).read_text(encoding="utf-8")
        assert "zhalslar.top" not in text.lower(), name
    readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    assert "原作者：饰乐（Zhalstar）" in readme
