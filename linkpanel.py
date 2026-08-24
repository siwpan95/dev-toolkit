"""图片链接勾选 / 缩略图预览面板（Notebook 标签页）。"""

import io
import os
import tempfile
from urllib.parse import urlparse

import tkinter as tk
from tkinter import ttk

import crawler_core  # 用于按魔数嗅探真实图片格式（封堵预览 RCE）

try:  # 缩略图需要 Pillow；缺失时优雅降级
    from PIL import Image, ImageTk

    PIL_OK = True
except Exception:  # pragma: no cover
    PIL_OK = False

from constants import THUMB_SIZE, PREVIEW_SIZE, THUMB_COLS
class LinkPanelMixin:

    @staticmethod
    def _short_url(text, n=72):
        text = text or ""
        return text if len(text) <= n else text[: n - 1] + "…"


    def _build_link_list(self, urls):
        self.found_urls = list(urls)
        for w in self.link_inner.winfo_children():
            w.destroy()
        self.link_checkbuttons = []
        self.link_vars = []
        self.link_thumbs = {}
        if not urls:
            ttk.Label(self.link_inner, text="未找到图片链接").pack(padx=10, pady=20)
            self._update_link_count()
            return
        for u in urls:
            var = tk.BooleanVar(value=True)
            row = ttk.Frame(self.link_inner)
            row.pack(anchor=tk.W, padx=4, pady=2, fill=tk.X)
            # 固定尺寸缩略图框，点击可用系统程序打开预览图
            thumb_box = tk.Frame(row, width=62, height=62, relief=tk.SOLID, borderwidth=1)
            thumb_box.pack_propagate(False)
            thumb_box.pack(side=tk.LEFT, padx=(0, 6))
            thumb = ttk.Label(thumb_box)
            thumb.pack(fill=tk.BOTH, expand=True)
            thumb_box.bind("<Button-1>", lambda e, uu=u: self._open_preview(uu))
            cb = ttk.Checkbutton(
                row,
                text=self._short_url(u),
                variable=var,
                command=self._update_link_count,
            )
            cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self.link_checkbuttons.append((u, var, cb))
            self.link_vars.append(var)
            self.link_thumbs[u] = thumb
        self.link_canvas.configure(scrollregion=self.link_canvas.bbox("all"))
        self._update_link_count()


    def _on_preview(self, url, raw):
        """主线程：缓存原始字节并贴缩略图到对应链接行（PhotoImage 必须在主线程创建）。"""
        self._cache_preview(url, raw)
        thumb = self.link_thumbs.get(url)
        if thumb is None or not PIL_OK:
            return
        try:
            img = Image.open(io.BytesIO(raw))
            img.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            thumb.configure(image=photo)
            thumb.image = photo  # 保持引用，防 GC
        except Exception:
            pass  # 极少数非图片字节则保留空框


    def _on_preview_progress(self, done, total, ok=0, skip=0):
        """主线程：根据预览抓取进度更新进度条 / 百分比 / 状态栏，并显示已生成/跳过统计。"""
        if total > 0:
            self.progress["maximum"] = total
            self.progress["value"] = done
            self.percent_label.config(text=f"{done / total * 100:.0f}%")
        if total > 0 and done >= total:
            self.stats_label.config(text=f"预览完成 · 已生成 {ok} · 跳过 {skip}")
        else:
            self.stats_label.config(
                text=f"正在生成预览 {done}/{total} · 已生成 {ok} · 跳过 {skip}"
            )


    def _open_preview(self, url):
        """点击链接行缩略图：把缓存的原始字节写成临时文件并调用系统默认程序打开。

        安全约束：临时文件扩展名不取信于 URL，而是先以安全的中间扩展名写出，
        再按文件头魔数推断真实图片格式；若魔数无法识别为已知图片（疑似伪造
        Content-Type 投毒的可执行文件），则拒绝打开，避免 os.startfile / xdg-open
        执行非图片文件造成条件性 RCE。
        """
        raw = self.preview_cache.get(url)
        if not raw:
            return
        fd, p = tempfile.mkstemp(prefix="crawler_preview_", suffix=".img")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            # 按真实魔数推断图片格式；非图片则拒绝打开
            ext = crawler_core.sniff_image_ext(p)
            if ext not in crawler_core.IMAGE_EXTENSIONS:
                url_ext = os.path.splitext(urlparse(url).path)[1].lower()
                ext = url_ext if url_ext in crawler_core.IMAGE_EXTENSIONS else None
            if ext is None:
                self._ui_log("预览内容不是可识别的图片，已拒绝打开（疑似伪装文件）。")
                return
            # 重命名为正确的图片扩展名，便于系统程序按真实类型打开
            base, _ = os.path.splitext(p)
            safe_path = base + ext
            os.replace(p, safe_path)
        except Exception as e:
            self._ui_log(f"无法打开预览: {e}")
            return
        try:
            self._open_file(safe_path)
        except Exception as e:
            self._ui_log(f"无法打开预览: {e}")


    def _update_link_count(self):
        n = len(self.link_checkbuttons)
        sel = sum(1 for _, var, _ in self.link_checkbuttons if var.get())
        self.link_count_label.config(text=f"已找到 {n} 张 · 已选 {sel} 张")


    def _toggle_all(self, state):
        for var in self.link_vars:
            var.set(state)
        self._update_link_count()


    def _toggle_invert(self):
        for var in self.link_vars:
            var.set(not var.get())
        self._update_link_count()


    def _selected_urls(self):
        return [u for u, var, _ in self.link_checkbuttons if var.get()]

    # -------------------------------------------------- 缩略图画廊

    def _clear_thumbnails(self):
        for w in self.thumb_inner.winfo_children():
            w.destroy()
        self._thumb_refs.clear()
        self._thumb_count = 0
        self._thumb_placeholder = ttk.Label(
            self.thumb_inner, text="下载完成后这里显示缩略图", foreground="gray"
        )
        self._thumb_placeholder.pack(padx=10, pady=20)


    def _add_thumbnail(self, filepath):
        """主线程：用 PIL 生成缩略图并加入网格；点击打开原图。"""
        if not PIL_OK:
            return
        try:
            img = Image.open(filepath)
            img.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
        except Exception:
            # 非有效图片（极少数情况下 HTML 误存为 .jpg）则跳过
            return

        if self._thumb_placeholder is not None:
            self._thumb_placeholder.destroy()
            self._thumb_placeholder = None

        cell = tk.Label(
            self.thumb_inner,
            image=photo,
            cursor="hand2",
            relief=tk.SOLID,
            borderwidth=1,
            bg=self._resolve_colors(self.current_theme)["panel"],
        )
        cell.image = photo  # 保持引用
        cell.bind("<Button-1>", lambda e, p=filepath: self._open_file(p))
        cell.grid(
            row=self._thumb_count // THUMB_COLS,
            column=self._thumb_count % THUMB_COLS,
            padx=4,
            pady=4,
            sticky="nsew",
        )
        self._thumb_refs.append(photo)
        self._thumb_count += 1
        self.thumb_canvas.configure(scrollregion=self.thumb_canvas.bbox("all"))


    def _on_thumb_scroll(self, event):
        self.thumb_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


    def _on_link_scroll(self, event):
        self.link_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

