from __future__ import annotations

import json
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_defaults(make_config):
    cfg = make_config()
    assert cfg.listening_room_url == ""
    assert cfg.search_config.song_limit == 5
    assert cfg.search_config.select_modes == ["text"]
    assert cfg.search_config.cards_per_row == 3
    assert cfg.search_config.candidate_ttl_minutes == 30
    assert cfg.send_config.send_modes == [
        "record_local",
        "record_link",
        "file_local",
        "file_link",
        "text",
    ]
    assert cfg.send_config.enable_comments is True
    assert cfg.send_config.enable_lyrics is False
    assert cfg.send_config.temp_ttl_hours == 72
    assert len(cfg.players.platforms()) == 13
    assert "netease" in cfg.players
    assert "qqmusic" in cfg.players
    assert "kugou" in cfg.players
    assert "unknown" not in cfg.players
    assert cfg.real_song_limit == 5


def test_legacy_listening_room_default_is_ignored(make_config):
    cfg = make_config({"listening_room_url": "https://zhalslar.top/listen/"})
    assert cfg.listening_room_url == ""
    cfg = make_config({"listening_room_url": "https://example.com/listen"})
    assert cfg.listening_room_url == "https://example.com/listen"


def test_modes_and_clamps(make_config):
    cfg = make_config(
        {
            "search_config": {
                "song_limit": 0,
                "select_modes": ["single", "card", "image", "image", "button", "text"],
                "cards_per_row": 99,
                "candidate_ttl_minutes": 0,
            },
            "send_config": {
                "send_modes": [
                    "card",
                    "native_card",
                    "record_local",
                    "record_link",
                    "bogus",
                    "record_local",
                    "text",
                ],
                "enable_comments": False,
                "enable_lyrics": True,
            },
        }
    )
    assert cfg.search_config.song_limit == 1
    assert cfg.search_config.select_modes == ["single", "image", "text"]
    assert cfg.search_config.cards_per_row == 5
    assert cfg.search_config.candidate_ttl_minutes == 1
    assert cfg.send_config.send_modes == [
        "card",
        "record_local",
        "record_link",
        "text",
    ]
    assert cfg.send_config.enable_comments is False
    assert cfg.send_config.enable_lyrics is True
    assert cfg.real_song_limit == 1


def test_invalid_numbers_fall_back(make_config):
    cfg = make_config(
        {
            "search_config": {
                "song_limit": "abc",
                "cards_per_row": True,
                "candidate_ttl_minutes": None,
            }
        }
    )
    assert cfg.search_config.song_limit == 5
    assert cfg.search_config.cards_per_row == 3
    assert cfg.search_config.candidate_ttl_minutes == 30


def test_temp_ttl_clamps_and_falls_back(make_config):
    assert (
        make_config({"send_config": {"temp_ttl_hours": -1}}).send_config.temp_ttl_hours
        == 0
    )
    assert (
        make_config({"send_config": {"temp_ttl_hours": 9000}}).send_config.temp_ttl_hours
        == 8760
    )
    assert (
        make_config({"send_config": {"temp_ttl_hours": "abc"}}).send_config.temp_ttl_hours
        == 72
    )
    assert (
        make_config({"send_config": {"temp_ttl_hours": True}}).send_config.temp_ttl_hours
        == 72
    )


def test_priority_duplicates_are_incremented_and_sorted(make_config):
    raw = {
        name: {"priority": 10 + index}
        for index, name in enumerate(
            [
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
        )
    }
    raw["netease"]["priority"] = 1
    raw["kuwo"]["priority"] = 1
    cfg = make_config(raw)
    priorities = [item["priority"] for item in cfg.players_template]
    assert len(priorities) == len(set(priorities))
    assert priorities == sorted(priorities)
    names = [item["__template_key"] for item in cfg.players_template]
    assert names[0] == "netease"
    assert names[1] == "kuwo"
    assert cfg.players_template[1]["priority"] == 2


def test_credentials_are_loaded_and_saved(tmp_path, plugin_import):
    config_module = plugin_import("core.config")
    data_dir = tmp_path / "plugin_data"
    data_dir.mkdir()
    (data_dir / "login_credentials.json").write_text(
        json.dumps(
            {
                "qqmusic": {"cookies": "qqmusic_key=abc", "uin": "123"},
                "kugou": {"cookies": "token=x; userid=y"},
            }
        ),
        encoding="utf-8",
    )
    cfg = config_module.PluginConfig({}, data_dir, plugin_dir=PLUGIN_ROOT)
    assert cfg.players.qqmusic.cookies == "qqmusic_key=abc"
    assert cfg.players.qqmusic.uin == "123"
    assert cfg.players.kugou.cookies == "token=x; userid=y"

    cfg.players.qqmusic.cookies = "qqmusic_key=def"
    cfg.players.qqmusic.uin = "456"
    cfg.players.kugou.cookies = "token=z; userid=w"
    cfg.save_config()
    saved = json.loads((data_dir / "login_credentials.json").read_text("utf-8"))
    assert saved == {
        "qqmusic": {"cookies": "qqmusic_key=def", "uin": "456"},
        "kugou": {"cookies": "token=z; userid=w"},
    }
