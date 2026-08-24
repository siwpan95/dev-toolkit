"""CrawlerConfig（config_schema.py）单元测试 —— D10「配置单一 schema」补全。

设计要点：
- config_schema.py 刻意保持 tkinter-free（只用标准库 + constants），因此本文件
  只 import config_schema / constants，可在无显示环境纯跑，不依赖 Tk。
- 覆盖 normalize 的类型转换 / 钳制 / 缺失回退 / 未知键忽略；to_rc_dict 的 14 键契约；
  from_mixin / to_mixin 的往返一致性与 getattr 守卫（属性缺失不抛错）。
- 用参数化覆盖 正常 / 边界 / 异常 输入，目标行覆盖率 ≥ 90%，关键分支（钳制边界、
  未知键、getattr 守卫）100%。
"""

import os
import sys
import types

# 与 `python -m pytest` 从仓库根目录运行一致地把根目录加入 sys.path，
# 同时兼容直接用 `pytest` 调用时仍能解析 config_schema / constants。
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest

from constants import (
    MAX_WORKERS,
    MIN_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE_LIMIT,
    MAX_PREVIEW_CACHE,
    USE_UA_ROTATION,
    RESPECT_ROBOTS,
    RESUME,
    DELAY_MIN,
    DELAY_MAX,
    PROXY,
)
from config_schema import CrawlerConfig

# ---------------------------------------------------------------- 测试替身

class _Var:
    """模拟 Tk StringVar / BooleanVar：.get()/.set() 均可用，便于往返校验。"""

    def __init__(self, value=None):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class _Entry:
    """模拟 Tk Entry：.get() 返回文本；.delete/.insert 模拟清空后写入。"""

    def __init__(self, text=""):
        self._text = text

    def get(self):
        return self._text

    def delete(self, _from, _to):
        self._text = ""

    def insert(self, _idx, text):
        self._text = text


class _Label:
    """模拟可配置文本的控件（如 dir_label）。"""

    def __init__(self):
        self.text = None

    def config(self, text=None):
        self.text = text


class _RootOk:
    def geometry(self):
        return "1024x768+10+10"


class _RootNoGeometry:
    pass


class _RootRaise:
    def geometry(self):
        raise RuntimeError("no display")


def _paned_raise():
    raise RuntimeError("boom")


class FullMixin:
    """拥有 from_mixin / to_mixin 需要的所有属性的「完整」替身。

    其各 _read_* 读取器返回固定值，to_mixin 的各 *Var 控件用 _Var 实现，
    便于断言「读出 → 写回 → 再读出」三者一致。
    """

    def __init__(self):
        # from_mixin 读取源
        self.url_entry = _Entry("  https://example.com  ")
        self.save_dir = _Var("C:/downloads")
        self._read_max_workers = lambda: 8
        self._read_max_preview_cache = lambda: 150
        self.current_theme = "dark"
        self._custom_theme = {"bg": "#000000"}
        self._read_proxy = lambda: "http://proxy:8080"
        self._read_use_ua_rotation = lambda: True
        self._read_respect_robots = lambda: False
        self._read_resume = lambda: True
        self._read_delay_min = lambda: 0.1
        self._read_delay_max = lambda: 0.5
        self.root = _RootOk()
        self.paned_ratio_default = 0.5
        self._get_paned_ratio = lambda: 0.3
        # to_mixin 写入目标
        self.dir_label = _Label()
        self.workers_var = _Var()
        self.preview_cache_var = _Var()
        self.max_preview_cache = None
        self.proxy_var = _Var()
        self.ua_rotation_var = _Var()
        self.robots_var = _Var()
        self.resume_var = _Var()
        self.delay_min_var = _Var()
        self.delay_max_var = _Var()

    def _apply_config_theme(self, theme):
        # 模拟 ConfigMixin._apply_config_theme：记录被应用的主题名
        self.applied_theme = theme
        self.current_theme = theme


class GuardMixin:
    """只有「必需」方法、没有任何可选控件的替身。

    用于验证 to_mixin 的 getattr 守卫：缺失 url_entry / *Var 等时不应抛
    AttributeError（_apply_config_theme 是 schema 约定的必需方法，必须存在）。
    """

    def _apply_config_theme(self, theme):
        self.applied_theme = theme


# 14 个持久化键的契约集合
EXPECTED_KEYS = {
    "url", "save_dir", "workers", "preview_cache", "theme", "custom_theme",
    "proxy", "use_ua_rotation", "respect_robots", "resume", "delay_min",
    "delay_max", "geometry", "paned_ratio",
}


# ---------------------------------------------------------------- 字段默认值契约

def test_dataclass_defaults_match_constants():
    cfg = CrawlerConfig()
    assert cfg.url == ""
    assert cfg.save_dir == ""
    assert cfg.workers == MAX_WORKERS
    assert cfg.preview_cache == MAX_PREVIEW_CACHE
    assert cfg.theme == ""
    assert cfg.custom_theme is None
    assert cfg.proxy == PROXY
    assert cfg.use_ua_rotation is USE_UA_ROTATION
    assert cfg.respect_robots is RESPECT_ROBOTS
    assert cfg.resume is RESUME
    assert cfg.delay_min == DELAY_MIN
    assert cfg.delay_max == DELAY_MAX
    assert cfg.geometry == ""
    assert cfg.paned_ratio is None


# ---------------------------------------------------------------- normalize: 类型转换

@pytest.mark.parametrize("raw,field,expected", [
    ({"workers": "8"}, "workers", 8),
    ({"preview_cache": "120"}, "preview_cache", 120),
    ({"delay_min": "0.3"}, "delay_min", 0.3),
    ({"delay_max": "0.7"}, "delay_max", 0.7),
    ({"workers": 8}, "workers", 8),
    ({"preview_cache": 120.0}, "preview_cache", 120),
    ({"delay_min": 0.3}, "delay_min", 0.3),
])
def test_normalize_type_coercion(raw, field, expected):
    cfg = CrawlerConfig.normalize(raw)
    assert getattr(cfg, field) == expected


@pytest.mark.parametrize("value,expected", [
    ("True", True),
    (1, True),
    ("http://p", True),       # 非空字符串 → True
    (True, True),
    ("", False),
    (0, False),
    (False, False),
])
def test_normalize_bool_fields(value, expected):
    cfg = CrawlerConfig.normalize({"use_ua_rotation": value})
    assert cfg.use_ua_rotation is expected


def test_normalize_str_fields_coerced():
    cfg = CrawlerConfig.normalize({"url": 123, "proxy": 456})
    assert cfg.url == "123"
    assert cfg.proxy == "456"


# ---------------------------------------------------------------- normalize: 钳制（边界）

@pytest.mark.parametrize("raw,expected", [
    ({"workers": 0}, 1),
    ({"workers": -5}, 1),
    ({"workers": 1}, 1),
    ({"workers": 32}, 32),
    ({"workers": 33}, 32),
    ({"workers": 100}, 32),
])
def test_normalize_workers_clamp(raw, expected):
    assert CrawlerConfig.normalize(raw).workers == expected


@pytest.mark.parametrize("raw,expected", [
    ({"preview_cache": 0}, MIN_PREVIEW_CACHE),
    ({"preview_cache": 5}, MIN_PREVIEW_CACHE),
    ({"preview_cache": 10}, MIN_PREVIEW_CACHE),
    ({"preview_cache": 2000}, MAX_PREVIEW_CACHE_LIMIT),
    ({"preview_cache": 9999}, MAX_PREVIEW_CACHE_LIMIT),
    ({"preview_cache": 150}, 150),
])
def test_normalize_preview_cache_clamp(raw, expected):
    assert CrawlerConfig.normalize(raw).preview_cache == expected


# ---------------------------------------------------------------- normalize: 转换失败回退

@pytest.mark.parametrize("raw,exp_workers,exp_pc", [
    ({"workers": "abc", "preview_cache": "xyz"}, MAX_WORKERS, MAX_PREVIEW_CACHE),
    ({"workers": None, "preview_cache": None}, MAX_WORKERS, MAX_PREVIEW_CACHE),
])
def test_normalize_int_failure_fallback(raw, exp_workers, exp_pc):
    cfg = CrawlerConfig.normalize(raw)
    assert cfg.workers == exp_workers
    assert cfg.preview_cache == exp_pc


@pytest.mark.parametrize("raw", [
    {"delay_min": "abc", "delay_max": "abc"},
    {"delay_min": None, "delay_max": None},
])
def test_normalize_delay_failure_fallback(raw):
    cfg = CrawlerConfig.normalize(raw)
    assert cfg.delay_min == DELAY_MIN
    assert cfg.delay_max == DELAY_MAX


# ---------------------------------------------------------------- normalize: 缺失键 / 未知键 / None

def test_normalize_missing_keys_defaults():
    cfg = CrawlerConfig.normalize({})
    assert cfg.workers == MAX_WORKERS
    assert cfg.preview_cache == MAX_PREVIEW_CACHE
    assert cfg.proxy == PROXY
    assert cfg.use_ua_rotation is USE_UA_ROTATION
    assert cfg.respect_robots is RESPECT_ROBOTS
    assert cfg.resume is RESUME
    assert cfg.delay_min == DELAY_MIN
    assert cfg.delay_max == DELAY_MAX
    assert cfg.theme == ""
    assert cfg.custom_theme is None
    assert cfg.geometry == ""
    assert cfg.paned_ratio is None


def test_normalize_none_raw():
    cfg = CrawlerConfig.normalize(None)
    assert cfg.workers == MAX_WORKERS
    assert cfg.url == ""


def test_normalize_unknown_keys_ignored():
    raw = {"url": "x", "bogus": 1, "another_unknown": [1, 2, 3], "workers": 4}
    cfg = CrawlerConfig.normalize(raw)
    assert cfg.workers == 4
    assert cfg.url == "x"
    # 未知键不影响字段，且 to_rc_dict 不含它们
    assert "bogus" not in cfg.to_rc_dict()
    assert "another_unknown" not in cfg.to_rc_dict()


# ---------------------------------------------------------------- normalize: theme / paned_ratio 边界

@pytest.mark.parametrize("value,expected", [
    (None, ""),
    ("dark", "dark"),
    ("", ""),
    ("light", "light"),
])
def test_normalize_theme(value, expected):
    assert CrawlerConfig.normalize({"theme": value}).theme == expected


@pytest.mark.parametrize("value,expected", [
    (None, None),
    (0.4, 0.4),
    (0, 0.0),
    ("0.4", 0.4),
    ("abc", None),   # ValueError → None
])
def test_normalize_paned_ratio(value, expected):
    assert CrawlerConfig.normalize({"paned_ratio": value}).paned_ratio == expected


# ---------------------------------------------------------------- to_rc_dict 契约

def test_to_rc_dict_exactly_14_keys():
    cfg = CrawlerConfig.normalize({"url": "u", "workers": 9})
    d = cfg.to_rc_dict()
    assert len(d) == 14
    assert set(d.keys()) == EXPECTED_KEYS


def test_to_rc_dict_matches_normalize_values():
    raw = {
        "url": "u", "save_dir": "s", "workers": "16", "preview_cache": "200",
        "theme": "dark", "custom_theme": {"a": 1}, "proxy": "p",
        "use_ua_rotation": False, "respect_robots": True, "resume": True,
        "delay_min": "0.2", "delay_max": "0.9", "geometry": "1x1", "paned_ratio": 0.4,
    }
    cfg = CrawlerConfig.normalize(raw)
    assert cfg.to_rc_dict() == {
        "url": "u", "save_dir": "s", "workers": 16, "preview_cache": 200,
        "theme": "dark", "custom_theme": {"a": 1}, "proxy": "p",
        "use_ua_rotation": False, "respect_robots": True, "resume": True,
        "delay_min": 0.2, "delay_max": 0.9, "geometry": "1x1", "paned_ratio": 0.4,
    }


# ---------------------------------------------------------------- from_mixin

def test_from_mixin_full_reads_all_fields():
    m = FullMixin()
    cfg = CrawlerConfig.from_mixin(m)
    assert cfg.url == "https://example.com"          # .strip() 去掉首尾空格
    assert cfg.save_dir == "C:/downloads"
    assert cfg.workers == 8
    assert cfg.preview_cache == 150
    assert cfg.theme == "dark"
    assert cfg.custom_theme == {"bg": "#000000"}
    assert cfg.proxy == "http://proxy:8080"
    assert cfg.use_ua_rotation is True
    assert cfg.respect_robots is False
    assert cfg.resume is True
    assert cfg.delay_min == 0.1
    assert cfg.delay_max == 0.5
    assert cfg.geometry == "1024x768+10+10"
    assert cfg.paned_ratio == 0.3


def test_from_mixin_minimal_no_attributes_uses_defaults():
    m = object()  # 完全没有属性
    cfg = CrawlerConfig.from_mixin(m)
    assert cfg.url == ""
    assert cfg.save_dir == ""
    assert cfg.workers == MAX_WORKERS
    assert cfg.preview_cache == MAX_PREVIEW_CACHE
    assert cfg.theme == ""
    assert cfg.custom_theme is None
    assert cfg.proxy == PROXY
    assert cfg.use_ua_rotation is USE_UA_ROTATION
    assert cfg.respect_robots is RESPECT_ROBOTS
    assert cfg.resume is RESUME
    assert cfg.delay_min == DELAY_MIN
    assert cfg.delay_max == DELAY_MAX
    assert cfg.geometry == ""
    assert cfg.paned_ratio is None


@pytest.mark.parametrize("root,expected_geometry", [
    (None, ""),
    (_RootNoGeometry(), ""),
    (_RootRaise(), ""),
    (_RootOk(), "1024x768+10+10"),
])
def test_from_mixin_root_geometry_branches(root, expected_geometry):
    m = types.SimpleNamespace(root=root)
    assert CrawlerConfig.from_mixin(m).geometry == expected_geometry


@pytest.mark.parametrize("kwargs,expected", [
    ({"_get_paned_ratio": lambda: 0.3, "paned_ratio_default": 0.5}, 0.3),
    ({"_get_paned_ratio": lambda: None, "paned_ratio_default": 0.5}, 0.5),
    ({"_get_paned_ratio": _paned_raise, "paned_ratio_default": 0.5}, 0.5),
    ({}, None),                          # 无 getter、无 default
    ({"paned_ratio_default": 0.7}, 0.7),  # 有 default 无 getter
])
def test_from_mixin_paned_ratio_branches(kwargs, expected):
    m = types.SimpleNamespace(**kwargs)
    assert CrawlerConfig.from_mixin(m).paned_ratio == expected


# ---------------------------------------------------------------- to_mixin

def test_to_mixin_full_writes_all_widgets():
    m = FullMixin()
    cfg = CrawlerConfig.normalize({
        "url": "https://x.com", "save_dir": "D:/out", "workers": 4,
        "preview_cache": 20, "theme": "light", "custom_theme": None,
        "proxy": "socks://p", "use_ua_rotation": False, "respect_robots": True,
        "resume": True, "delay_min": 0.05, "delay_max": 0.8,
    })
    cfg.to_mixin(m)

    assert m.url_entry.get() == "https://x.com"
    assert m.save_dir.get() == "D:/out"
    assert m.dir_label.text == "D:/out"
    assert m.workers_var.get() == "4"
    assert m.preview_cache_var.get() == "20"
    assert m.max_preview_cache == 20
    assert m._custom_theme is None
    assert m.proxy_var.get() == "socks://p"
    assert m.ua_rotation_var.get() is False
    assert m.robots_var.get() is True
    assert m.resume_var.get() is True
    assert m.delay_min_var.get() == "0.05"
    assert m.delay_max_var.get() == "0.8"
    assert m.applied_theme == "light"


def test_to_mixin_guard_no_widgets_does_not_raise():
    m = GuardMixin()
    cfg = CrawlerConfig.normalize({"workers": 4, "preview_cache": 20})
    cfg.to_mixin(m)  # 缺失所有可选控件时不应抛 AttributeError
    assert m.max_preview_cache == 20
    assert m._custom_theme is None
    assert m.applied_theme == ""  # theme 默认空串


def test_to_mixin_guard_clamps_before_writing():
    m = GuardMixin()
    cfg = CrawlerConfig.normalize({"workers": 999, "preview_cache": 99999})
    cfg.to_mixin(m)
    assert m.max_preview_cache == MAX_PREVIEW_CACHE_LIMIT  # 钳制后写入运行期上限


# ---------------------------------------------------------------- 往返一致性

def test_from_to_mixin_roundtrip_stable():
    m = FullMixin()
    cfg1 = CrawlerConfig.from_mixin(m)
    cfg1.to_mixin(m)          # 写回界面控件 / 运行期状态
    cfg2 = CrawlerConfig.from_mixin(m)  # 再次读出
    assert cfg2 == cfg1       # 往返稳定，无信息丢失 / 漂移


def test_from_mixin_to_rc_dict_persistence_consistency():
    m = FullMixin()
    cfg = CrawlerConfig.from_mixin(m)
    d = cfg.to_rc_dict()
    assert len(d) == 14
    assert d["url"] == "https://example.com"
    assert d["workers"] == 8
    assert d["preview_cache"] == 150
    assert d["paned_ratio"] == 0.3
    assert d["geometry"] == "1024x768+10+10"
