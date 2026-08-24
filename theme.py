"""主题系统：调色板、Windows 深色检测、配色解析与自定义。"""

import tkinter as tk
from tkinter import ttk, colorchooser

try:  # 仅 Windows 提供，其它平台回退
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

# --------------------------------------------------------------- 主题调色板
# 每套主题：bg 应用背景 / panel 面板与输入框 / fg 文本 / muted 次要文本 /
#           field 输入区背景 / btn 主按钮 / btn_fg 主按钮文字 / btn_active 悬停 /
#           accent 进度条与强调 / trough 进度槽 / border 边框
THEMES = {
    "light": {
        "bg": "#f4f5f7",
        "panel": "#ffffff",
        "fg": "#1f2430",
        "muted": "#6b7280",
        "field": "#ffffff",
        "btn": "#4f46e5",
        "btn_fg": "#ffffff",
        "btn_active": "#4338ca",
        "accent": "#4f46e5",
        "trough": "#e5e7eb",
        "border": "#e5e7eb",
        "danger": "#dc2626",
    },
    "dark": {
        "bg": "#14161b",
        "panel": "#1e2128",
        "fg": "#e6e9ef",
        "muted": "#9aa3b2",
        "field": "#272b33",
        "btn": "#6366f1",
        "btn_fg": "#ffffff",
        "btn_active": "#4f46e5",
        "accent": "#818cf8",
        "trough": "#2a2e37",
        "border": "#2a2e37",
        "danger": "#ef4444",
    },
}

THEME_LABELS = {"system": "跟随系统", "light": "浅色", "dark": "深色", "custom": "自定义..."}


def _detect_system_dark():
    """通过注册表判断 Windows 是否处于深色模式；其它平台回退 False。"""
    if winreg is None:
        return False
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return val == 0
    except Exception:
        return False


class ThemeMixin:

    @staticmethod
    def _resolve_theme(_ignored, name):
        if name == "system":
            return "dark" if _detect_system_dark() else "light"
        return name


    def _resolve_colors(self, name):
        """返回某主题名对应的完整配色字典（供 _apply_theme / 缩略图底色使用）。"""
        if name == "system":
            return THEMES["dark" if _detect_system_dark() else "light"]
        if name == "custom":
            base = dict(THEMES["light"])
            custom = getattr(self, "_custom_theme", None)
            if isinstance(custom, dict):
                base.update(custom)
            return base
        return THEMES.get(name, THEMES["light"])


    def _build_custom_theme(self, c):
        """把用户编辑的 6 个主色扩展为完整配色字典（其余键由主色派生）。"""
        accent = c["accent"]
        return {
            "bg": c["bg"],
            "panel": c["panel"],
            "fg": c["fg"],
            "muted": c.get("muted", c["fg"]),
            "field": c["field"],
            "btn": c.get("btn", c["panel"]),
            "btn_fg": c.get("btn_fg", c["fg"]),
            "btn_active": c.get("btn_active", accent),
            "accent": accent,
            "trough": c.get("trough", c["panel"]),
            "border": c.get("border", accent),
            "danger": c["danger"],
        }


    @staticmethod
    def _darken(hexc, factor=0.85):
        """将十六进制颜色按系数调暗（用于 danger 按钮的悬停态）。"""
        if not isinstance(hexc, str):
            return hexc
        s = hexc.lstrip("#")
        if len(s) != 6:
            return hexc
        try:
            r, g, b = (int(s[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return hexc
        return "#%02x%02x%02x" % (
            max(0, int(r * factor)),
            max(0, int(g * factor)),
            max(0, int(b * factor)),
        )


    @staticmethod
    def _reset_primary_colors(primary, name):
        """把 primary 调色板重置为某内置主题（light/dark）的 6 个主色。

        供自定义配色对话框的「重置为浅色/深色」按钮使用；原地修改并返回 primary。
        """
        base = THEMES.get(name, THEMES["light"])
        for key in list(primary.keys()):
            if key in base:
                primary[key] = base[key]
        return primary


    def _apply_theme(self, name):
        """根据主题名统一配置 ttk 样式与 tk 控件颜色（仅主线程调用）。"""
        self.current_theme = name
        colors = self._resolve_colors(name)
        bg, panel, fg, muted = (
            colors["bg"],
            colors["panel"],
            colors["fg"],
            colors["muted"],
        )
        field, btn, btn_fg, btn_active = (
            colors["field"],
            colors["btn"],
            colors["btn_fg"],
            colors["btn_active"],
        )
        accent, trough, border = colors["accent"], colors["trough"], colors["border"]

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=bg, foreground=fg, font=("Segoe UI", 10))
        style.configure("TFrame", background=bg)
        style.configure("TLabel", background=bg, foreground=fg)
        style.configure(
            "TLabelFrame", background=bg, foreground=fg, borderwidth=1, relief="groove"
        )
        style.configure(
            "TLabelFrame.Label",
            background=bg,
            foreground=fg,
            font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "TButton",
            background=panel,
            foreground=fg,
            borderwidth=1,
            relief="raised",
            padding=(10, 5),
        )
        style.map("TButton", background=[("active", border), ("disabled", panel)])
        style.configure("TEntry", fieldbackground=field, foreground=fg, insertcolor=fg)
        style.configure("TCombobox", fieldbackground=field, foreground=fg)
        style.configure("TSpinbox", fieldbackground=field, foreground=fg)
        style.configure(
            "Horizontal.TProgressbar", background=accent, troughcolor=trough, borderwidth=0
        )
        style.configure(
            "Accent.TButton",
            background=btn,
            foreground=btn_fg,
            borderwidth=0,
            padding=(12, 6),
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("active", btn_active), ("disabled", trough)],
        )
        style.configure(
            "Danger.TButton",
            background=colors["danger"],
            foreground="#ffffff",
            borderwidth=0,
            padding=(12, 6),
        )
        style.map(
            "Danger.TButton",
            background=[("active", self._darken(colors["danger"])), ("disabled", trough)],
        )
        style.configure("TNotebook", background=bg, borderwidth=0)
        style.configure(
            "TNotebook.Tab", background=panel, foreground=fg, padding=(12, 5)
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", bg)],
            foreground=[("selected", fg)],
        )

        # tk 原生控件单独着色
        self.root.configure(bg=bg)
        self.log_text.configure(
            bg=panel,
            fg=fg,
            insertbackground=fg,
            selectbackground=accent,
            selectforeground=btn_fg,
        )
        self.thumb_canvas.configure(bg=panel)
        self.thumb_inner.configure(bg=panel)
        self.link_canvas.configure(bg=panel)
        self.link_inner.configure(bg=panel)
        self.dir_label.configure(background=field, foreground=fg)
        self.stats_label.configure(foreground=muted)
        self.percent_label.configure(foreground=fg)
        if getattr(self, "_thumb_placeholder", None) is not None:
            self._thumb_placeholder.configure(foreground=muted, background=panel)


    def _on_theme_change(self, event=None):
        label = self.theme_var.get()
        name = next((k for k, v in THEME_LABELS.items() if v == label), "system")
        if name == "custom":
            if not self._open_custom_theme_editor():
                # 用户取消编辑：把下拉框恢复到当前主题
                self.theme_var.set(THEME_LABELS.get(self.current_theme, "跟随系统"))
            return
        self._apply_theme(name)
        self._persist_rc()  # 主题变化即写入统一配置
        self._ui_log(f"主题已切换为：{THEME_LABELS.get(name, name)}")


    def _open_custom_theme_editor(self):
        """打开自定义配色对话框，返回 True 表示用户应用，False 表示取消。

        编辑 6 个主色（背景/面板/文本/强调/输入区/危险），其余键由主色派生。
        当前配色作为初始值预填；应用后立即生效并写入 .crawlerrc。
        """
        current = self._resolve_colors(self.current_theme)
        primary = {
            "bg": current["bg"],
            "panel": current["panel"],
            "fg": current["fg"],
            "accent": current["accent"],
            "field": current["field"],
            "danger": current["danger"],
        }
        theme_before = self.current_theme      # 进入编辑器前的主题（取消时还原）
        custom_before = self._custom_theme    # 进入编辑器前的自定义配色
        win = tk.Toplevel(self.root)
        win.title("自定义配色")
        win.transient(self.root)
        win.grab_set()
        win.resizable(False, False)

        swatches = {}
        order = [
            ("背景 bg", "bg"),
            ("面板 panel", "panel"),
            ("文本 fg", "fg"),
            ("强调 accent", "accent"),
            ("输入区 field", "field"),
            ("危险 danger", "danger"),
        ]

        def pick(key):
            chosen = colorchooser.askcolor(
                initialcolor=primary[key], title=f"选择{key}颜色"
            )
            if chosen and chosen[1]:
                primary[key] = chosen[1]
                swatches[key].config(bg=chosen[1])

        for i, (label, key) in enumerate(order):
            ttk.Label(win, text=label).grid(
                row=i, column=0, padx=8, pady=4, sticky=tk.W
            )
            sw = tk.Frame(
                win, width=28, height=20, relief=tk.SOLID, borderwidth=1, bg=primary[key]
            )
            sw.grid(row=i, column=1, padx=4, pady=4)
            swatches[key] = sw
            ttk.Button(win, text="选择", command=lambda k=key: pick(k)).grid(
                row=i, column=2, padx=4, pady=4
            )

        def refresh_swatches():
            for k, sw in swatches.items():
                sw.config(bg=primary[k])

        def reset_to(name):
            self._reset_primary_colors(primary, name)
            refresh_swatches()
            self._apply_theme(name)  # 实时预览：主窗口立即切换到该主题

        result = {"ok": False}

        def apply():
            self._custom_theme = self._build_custom_theme(primary)
            self.theme_var.set(THEME_LABELS["custom"])
            self._apply_theme("custom")
            self._persist_rc()
            result["ok"] = True
            self._ui_log("已应用自定义配色。")
            win.destroy()

        def cancel():
            # 还原到进入编辑器前的主题与自定义配色（取消即不过问任何改动）
            self._custom_theme = custom_before
            self._apply_theme(theme_before)
            self.theme_var.set(THEME_LABELS.get(theme_before, "跟随系统"))
            win.destroy()

        # 一键把编辑中的 6 主色重置为内置浅色 / 深色调色板
        reset_frame = ttk.Frame(win)
        reset_frame.grid(row=len(order), column=0, columnspan=3, pady=(0, 2))
        ttk.Button(
            reset_frame, text="重置为浅色", command=lambda: reset_to("light")
        ).pack(side=tk.LEFT, padx=6)
        ttk.Button(
            reset_frame, text="重置为深色", command=lambda: reset_to("dark")
        ).pack(side=tk.LEFT, padx=6)

        btn_frame = ttk.Frame(win)
        btn_frame.grid(row=len(order) + 1, column=0, columnspan=3, pady=8)
        ttk.Button(btn_frame, text="应用", command=apply, style="Accent.TButton").pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(btn_frame, text="取消", command=cancel).pack(side=tk.LEFT, padx=6)

        win.wait_window(win)
        return result["ok"]

    # ----------------------------------------------------- 主线程 UI 更新
