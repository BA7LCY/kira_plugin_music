from __future__ import annotations

import importlib
import os
import sys
import types
import uuid
from pathlib import Path
from typing import Any

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "kira_music_plugin"


def _find_kira_root() -> Path | None:
    candidates: list[Path] = []
    for env_name in ("KIRA_AI_ROOT", "KIRA_ROOT"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value))
    candidates.extend(
        [
            PLUGIN_ROOT.parent / "KiraAI",
            PLUGIN_ROOT / "KiraAI",
            PLUGIN_ROOT.parent.parent / "KiraAI",
        ]
    )
    for candidate in candidates:
        try:
            root = candidate.resolve()
        except OSError:
            continue
        if (root / "core" / "plugin" / "__init__.py").is_file():
            return root
    return None


KIRA_ROOT = _find_kira_root()

# 插件有自己的顶层 core 包；把插件根移出 sys.path，并让 KiraAI 优先，
# 这样接入层里的 import core... 总是命中宿主。
sys.path[:] = [
    entry for entry in sys.path if Path(entry or ".").resolve() != PLUGIN_ROOT
]
if KIRA_ROOT is not None and str(KIRA_ROOT) not in sys.path:
    sys.path.insert(0, str(KIRA_ROOT))

# KiraAI 的日志模块在首次导入时会打开 <data>/log.log。把宿主数据目录指向
# 工作区的临时目录，测试就不依赖当前工作目录，也不会在插件目录生成运行数据。
if KIRA_ROOT is not None:
    from core.utils import path_utils

    host_data_dir = PLUGIN_ROOT.parent / ".tmp" / "kira-music-test-host-data"
    host_data_dir.mkdir(parents=True, exist_ok=True)
    path_utils.init_paths(data_dir=str(host_data_dir))


def _ensure_package() -> None:
    if PACKAGE_NAME not in sys.modules:
        package = types.ModuleType(PACKAGE_NAME)
        package.__path__ = [str(PLUGIN_ROOT)]
        package.__package__ = PACKAGE_NAME
        sys.modules[PACKAGE_NAME] = package


@pytest.fixture(scope="session")
def plugin_import():
    def _import(relative: str) -> Any:
        _ensure_package()
        return importlib.import_module(f"{PACKAGE_NAME}.{relative}")

    return _import


@pytest.fixture(scope="session")
def kira_root() -> Path:
    if KIRA_ROOT is None:
        pytest.skip("未找到 KiraAI 宿主目录，跳过需要宿主的测试")
    return KIRA_ROOT


@pytest.fixture()
def tmp_path(request):
    """提供可访问的测试临时目录。

    pytest 自带的 tmp_path 在 Windows 下用 0o700 创建目录，低完整性沙箱里的
    Python 进程会因 ACL 无法列出或清理它。这里用默认权限创建目录，并把根目录
    放在工作区的 .tmp 下；测试产物不删除，方便失败后排查。
    """
    root = Path(
        os.environ.get(
            "KIRA_MUSIC_TEST_TMP",
            str(PLUGIN_ROOT.parent / ".tmp" / "kira-music-tests"),
        )
    )
    root.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(
        char if char.isalnum() or char in "-_" else "_" for char in request.node.name
    )[:60]
    path = root / f"{safe_name}-{uuid.uuid4().hex[:8]}"
    path.mkdir()
    return path


@pytest.fixture()
def make_config(tmp_path, plugin_import):
    config_module = plugin_import("core.config")

    def _make(raw: dict[str, Any] | None = None, plugin_dir: Path | None = None):
        return config_module.PluginConfig(
            raw or {},
            tmp_path / "plugin_data",
            plugin_dir=plugin_dir or PLUGIN_ROOT,
        )

    return _make
