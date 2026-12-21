from __future__ import annotations

import json
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from types import MappingProxyType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from .logging import logger

_SELECT_MODES = ("single", "image", "text")
_SEND_MODES = ("card", "record_link", "record_local", "file_link", "file_local", "text")
_CREDENTIAL_PLATFORMS = ("qqmusic", "kugou")
# 旧版默认听歌房链接；运行时按未配置处理，避免继续使用这个地址。
_LEGACY_LISTENING_ROOM_URL = "https://zhalslar.top/listen"


class ConfigNode:
    """Read-only view over one configuration dictionary."""

    _SCHEMA_CACHE: dict[type, dict[str, type]] = {}
    _FIELDS_CACHE: dict[type, set[str]] = {}

    @classmethod
    def _schema(cls) -> dict[str, type]:
        return cls._SCHEMA_CACHE.setdefault(cls, get_type_hints(cls))

    @classmethod
    def _fields(cls) -> set[str]:
        return cls._FIELDS_CACHE.setdefault(
            cls,
            {key for key in cls._schema() if not key.startswith("_")},
        )

    @staticmethod
    def _is_optional(tp: type) -> bool:
        if get_origin(tp) in (Union, UnionType):
            return type(None) in get_args(tp)
        return False

    def __init__(self, data: MutableMapping[str, Any]):
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_children", {})
        for key, tp in self._schema().items():
            if key.startswith("_"):
                continue
            if key in data:
                continue
            if hasattr(self.__class__, key):
                continue
            if self._is_optional(tp):
                continue
            logger.warning(f"[config:{self.__class__.__name__}] miss key: {key}")

    def __getattr__(self, key: str) -> Any:
        if key in self._fields():
            value = self._data.get(key)
            tp = self._schema().get(key)
            if isinstance(tp, type) and issubclass(tp, ConfigNode):
                children: dict[str, ConfigNode] = self.__dict__["_children"]
                if key not in children:
                    if not isinstance(value, MutableMapping):
                        raise TypeError(
                            f"[config:{self.__class__.__name__}] "
                            f"key {key} need dict but {type(value).__name__}"
                        )
                    children[key] = tp(value)
                return children[key]
            return value

        if key in self.__dict__:
            return self.__dict__[key]
        raise AttributeError(key)

    def __setattr__(self, key: str, value: Any) -> None:
        if key in self._fields():
            self._data[key] = value
            return
        object.__setattr__(self, key, value)

    def raw_data(self) -> Mapping[str, Any]:
        return MappingProxyType(self._data)


class ConfigNodeContainer:
    """Wrap platform nodes keyed by their template identifier."""

    def __init__(
        self,
        nodes: list[dict[str, Any]],
        item_cls: type[ConfigNode],
        key_name: str = "__template_key",
    ):
        self._nodes: dict[str, ConfigNode] = {}
        for node in nodes:
            key = node.get(key_name)
            if not key:
                logger.warning(f"[music] miss {key_name}, skip platform config")
                continue
            if key in self._nodes:
                logger.warning(f"[music] duplicate platform config: {key}")
            self._nodes[key] = item_cls(node)

    def __getattr__(self, name: str) -> ConfigNode:
        if name in self._nodes:
            return self._nodes[name]
        raise AttributeError(name)

    def __iter__(self):
        return iter(self._nodes.values())

    def keys(self):
        return self._nodes.keys()

    def __contains__(self, name: object) -> bool:
        return name in self._nodes

    def items(self):
        return self._nodes.items()


class MusicPlayerItem(ConfigNode):
    """Configuration for one music source platform."""

    __template_key: str
    enable: bool
    priority: int
    default_sub_source: str | None
    base_url: str | None
    api_token: str | None
    region: str | None
    uin: str | None
    cookies: str | None
    proxy: str | None
    enc_sec_key: str | None
    enc_params: str | None
    quality: str | None
    username: str | None
    password: str | None

    @property
    def name(self) -> str:
        return self._data.get("__template_key", "")


class MusicPlayerConfig(ConfigNodeContainer):
    """Typed collection of configured music source platforms."""

    netease: MusicPlayerItem
    netease_api: MusicPlayerItem
    kuwo: MusicPlayerItem
    qqmusic: MusicPlayerItem
    kugou: MusicPlayerItem
    kugou_api: MusicPlayerItem
    soda: MusicPlayerItem
    txqq: MusicPlayerItem
    hgovo: MusicPlayerItem
    neko: MusicPlayerItem
    xunhuisi: MusicPlayerItem
    apple: MusicPlayerItem
    subsonic: MusicPlayerItem

    def __init__(self, nodes: list[dict[str, Any]]):
        super().__init__(nodes, item_cls=MusicPlayerItem)

    def platforms(self) -> list[str]:
        return list(self._nodes.keys())

    def enabled_platforms(self) -> list[str]:
        return [name for name, config in self._nodes.items() if config.enable]


class SearchConfig(ConfigNode):
    song_limit: int
    select_modes: list[str]
    cards_per_row: int
    candidate_ttl_minutes: int


class SendConfig(ConfigNode):
    send_modes: list[str]
    enable_comments: bool
    enable_lyrics: bool
    temp_ttl_hours: int


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _schema_defaults(schema: Mapping[str, Any]) -> dict[str, Any]:
    defaults: dict[str, Any] = {}
    for key, spec in schema.items():
        if not isinstance(spec, Mapping):
            continue
        if spec.get("type") == "section":
            defaults[key] = _schema_defaults(_as_dict(spec.get("fields")))
        else:
            defaults[key] = spec.get("default")
    return defaults


def _merge_defaults(base: Any, override: Any) -> Any:
    if isinstance(base, Mapping):
        result = dict(base)
        if isinstance(override, Mapping):
            for key, value in override.items():
                if key in result:
                    result[key] = _merge_defaults(result[key], value)
                else:
                    result[key] = value
        return result
    return override if override is not None else base


class PluginConfig:
    """Normalized configuration for the KiraAI music plugin.

    KiraAI already merges schema defaults before constructing the plugin.  The
    same defaults are merged here as well so tests and standalone calls can use
    this class without the host.
    """

    def __init__(
        self,
        config: Mapping[str, Any],
        data_dir: Path,
        plugin_dir: Path | None = None,
    ):
        self._raw = dict(config or {})
        self.plugin_dir = (
            Path(plugin_dir)
            if plugin_dir is not None
            else Path(__file__).resolve().parent.parent
        )
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir = self.data_dir / "temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "music.db"
        self.font_path = self.plugin_dir / "fonts" / "simhei.ttf"
        self.default_template_file = self.plugin_dir / "default_template.json"

        schema = self._load_schema()
        defaults = _schema_defaults(schema)
        merged = _as_dict(_merge_defaults(defaults, self._raw))

        listening_room_url = str(merged.get("listening_room_url") or "").strip()
        if listening_room_url.rstrip("/").lower() == _LEGACY_LISTENING_ROOM_URL:
            logger.info("检测到旧版默认听歌房链接，已按未配置处理")
            listening_room_url = ""
        self.listening_room_url = listening_room_url
        self.search_config = SearchConfig(_as_dict(merged.get("search_config")))
        self.send_config = SendConfig(_as_dict(merged.get("send_config")))
        self._normalize_modes()

        self._credentials = self._load_credentials()
        self.players_template = self._build_players(merged)
        self._normalize_player_priorities()
        self._players = MusicPlayerConfig(self.players_template)

    def _load_schema(self) -> dict[str, Any]:
        schema_file = self.plugin_dir / "schema.json"
        try:
            return _as_dict(json.loads(schema_file.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning(f"[music] failed to read schema.json: {exc}")
            return {}

    def _normalize_modes(self) -> None:
        select_modes: list[str] = []
        raw_select = self.search_config.select_modes
        if isinstance(raw_select, list):
            for item in raw_select:
                mode = str(item).partition("(")[0].strip()
                if mode in _SELECT_MODES and mode not in select_modes:
                    select_modes.append(mode)
        self.search_config.select_modes = select_modes or ["text"]

        send_modes: list[str] = []
        raw_send = self.send_config.send_modes
        if isinstance(raw_send, list):
            for item in raw_send:
                mode = str(item).partition("(")[0].strip()
                if mode in _SEND_MODES and mode not in send_modes:
                    send_modes.append(mode)
        self.send_config.send_modes = send_modes or ["text"]

        self.search_config.song_limit = _clamp(
            _as_int(self.search_config.song_limit, 5), 1, 20
        )
        self.search_config.cards_per_row = _clamp(
            _as_int(self.search_config.cards_per_row, 3), 1, 5
        )
        self.search_config.candidate_ttl_minutes = _clamp(
            _as_int(self.search_config.candidate_ttl_minutes, 30), 1, 1440
        )
        self.send_config.temp_ttl_hours = _clamp(
            _as_int(self.send_config.temp_ttl_hours, 72), 0, 8760
        )

    def _build_players(self, merged: Mapping[str, Any]) -> list[dict[str, Any]]:
        players: list[dict[str, Any]] = []
        for name in MusicPlayerConfig.__annotations__:
            node = _as_dict(merged.get(name))
            node["__template_key"] = name
            node["enable"] = bool(node.get("enable", False))
            node["priority"] = _as_int(node.get("priority"), 100)
            credentials = _as_dict(self._credentials.get(name))
            if credentials.get("cookies"):
                node["cookies"] = str(credentials["cookies"])
            if credentials.get("uin"):
                node["uin"] = str(credentials["uin"])
            players.append(node)
        return players

    def _normalize_player_priorities(self) -> None:
        used_priorities: set[int] = set()
        for player in self.players_template:
            priority = _as_int(player.get("priority"), 100)
            if priority in used_priorities:
                while priority in used_priorities:
                    priority += 1
                player["priority"] = priority
                logger.warning(
                    f"[music] duplicate priority for {player.get('__template_key')}; "
                    f"using {priority}"
                )
            used_priorities.add(priority)
        self.players_template.sort(
            key=lambda player: _as_int(player.get("priority"), 100)
        )

    def _load_credentials(self) -> dict[str, Any]:
        credentials_file = self.data_dir / "login_credentials.json"
        try:
            if credentials_file.exists():
                return _as_dict(
                    json.loads(credentials_file.read_text(encoding="utf-8"))
                )
        except Exception as exc:
            logger.warning(f"[music] failed to read login credentials: {exc}")
        return {}

    def save_config(self) -> None:
        """Persist QR-login credentials without rewriting the KiraAI config file."""
        credentials: dict[str, dict[str, str]] = {}
        for name in _CREDENTIAL_PLATFORMS:
            try:
                node = getattr(self._players, name)
            except AttributeError:
                continue
            item: dict[str, str] = {}
            cookies = getattr(node, "cookies", "") or ""
            if cookies:
                item["cookies"] = str(cookies)
            if name == "qqmusic":
                uin = getattr(node, "uin", "") or ""
                if uin:
                    item["uin"] = str(uin)
            if item:
                credentials[name] = item
        target = self.data_dir / "login_credentials.json"
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(credentials, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(target)

    @property
    def players(self) -> MusicPlayerConfig:
        return self._players

    @property
    def real_song_limit(self) -> int:
        if "single" in self.search_config.select_modes:
            return 1
        return self.search_config.song_limit
