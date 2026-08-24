"""配置持久化（.crawlerrc）与 JSON 配置导入/导出。

配置真相收敛于 config_schema.CrawlerConfig（dataclass）：默认值、类型转换、
钳制边界从此只有单一来源。本模块只负责「与 .crawlerrc / JSON 文件 / Tk 控件」的
读写桥接，不再内联任何默认值或钳制逻辑（原 _persist_rc / _build_config_dict 两份
近乎相同的手写字典已删除）。
"""

import json
import os
from tkinter import filedialog

from config_schema import CrawlerConfig
from theme import THEME_LABELS

CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".crawlerrc"
)


class ConfigMixin:

    def _read_rc(self):
        """读取 .crawlerrc（统一配置：theme/url/save_dir/workers），缺失或损坏回退 {}。"""
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}

    def _write_rc(self, data):
        """将配置字典写入 .crawlerrc（统一持久化入口）。"""
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _persist_rc(self):
        """把当前界面上的全部配置项收集并写入 .crawlerrc。

        包含：主题 / URL / 保存目录 / 并发线程数 / 窗口几何 / 分栏比例，
        以及 v2 增强项：代理、UA 轮换、robots 遵守、断点续传、礼貌延时。

        收集逻辑全部委托 CrawlerConfig.from_mixin（单点真相），输出键集合 /
        值与原 _persist_rc 逐字节一致。
        """
        self._write_rc(CrawlerConfig.from_mixin(self).to_rc_dict())

    # -------------------------------------------------- 窗口尺寸 / 分栏比例

    def _build_config_dict(self):
        """构造可导出的配置字典（不含弹窗 / 文件 IO，便于单测）。

        与 .crawlerrc 不同，导出配置不含窗口几何与分栏比例（这两项属于运行时布局，
        不属于「用户配置」），其余键集合 / 值与原实现逐字节一致。
        """
        data = CrawlerConfig.from_mixin(self).to_rc_dict()
        data.pop("geometry", None)
        data.pop("paned_ratio", None)
        return data

    def _apply_config_dict(self, cfg):
        """把配置字典应用到界面与运行期状态（不含弹窗 / 文件 IO，便于单测）。"""
        CrawlerConfig.normalize(cfg).to_mixin(self)

    # -------------------------------------------------- 主题应用（需 THEME_LABELS）

    def _apply_config_theme(self, theme):
        """把（已归一化的）主题名应用到 combobox 显示与运行期。

        等价于原 _apply_config_dict 中的主题回退：未知主题名回退到当前主题。
        因 THEME_LABELS 来自 theme（依赖 tkinter），该逻辑保留在 config.py，
        由 CrawlerConfig.to_mixin 委托调用。
        """
        if theme not in THEME_LABELS:
            theme = self.current_theme
        self.theme_var.set(THEME_LABELS.get(theme, "跟随系统"))
        self._apply_theme(theme)

    # -------------------------------------------------- 文件导入 / 导出

    def save_config(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON 配置文件", "*.json")],
            initialfile="crawler_config.json",
        )
        if not path:
            return
        cfg = self._build_config_dict()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            self._persist_rc()  # 同步写入统一配置
            self._ui_log(f"配置已保存: {path}")
        except Exception as e:
            self._ui_log(f"保存配置失败: {e}")

    def load_config(self):
        path = filedialog.askopenfilename(filetypes=[("JSON 配置文件", "*.json")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self._apply_config_dict(cfg)
            self._persist_rc()  # 同步写入统一配置
            self._ui_log(f"配置已加载: {path}")
        except Exception as e:
            self._ui_log(f"加载配置失败: {e}")

    def _on_close(self):
        self._persist_rc()  # 关闭窗口时持久化当前配置
        self.root.destroy()
