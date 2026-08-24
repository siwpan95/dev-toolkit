"""爬虫 UI 编排（薄层）：主线程前置校验 / 状态切换，工作流委托 CrawlerEngine。

v15.1（ADR-0010 第二阶段）：原本内联在本 Mixin 的子线程工作流
（_analyze_worker / _fetch_previews_blocking / _preview_one / _download_worker）
已迁入 crawler_engine.CrawlerEngine（tkinter-free）。本 Mixin 只保留：

  - 主线程可触 Tk 的入口（analyze_page / download_selected / stop_crawl /
    browse_directory / _open_file）；
  - 点击时刻的参数快照：CrawlerConfig.from_mixin(self) → CrawlPolicy.from_config，
    随后按参数传给引擎（引擎不读任何控件）；
  - 后台线程的 spawn（daemon 线程语义与旧实现一致）。

引擎实例 self.engine 由 BaseApp.__init__ 创建并注入共享状态
（crawl_events / accumulator / preview_cache / preview_cache_lock）。
"""

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from config_schema import CrawlerConfig, CrawlPolicy


class CrawlMixin:

    def _open_file(self, path):
        try:
            if os.name == "nt":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.run(["open", path], check=False)
            else:
                subprocess.run(["xdg-open", path], check=False)
        except Exception as e:
            self._ui_log(f"无法打开文件: {e}")

    # -------------------------------------------------- 统计与格式化辅助

    def browse_directory(self):
        directory = filedialog.askdirectory(initialdir=self.save_dir.get())
        if directory:
            self.save_dir.set(directory)
            self.dir_label.config(text=directory)
            self._persist_rc()  # 保存目录变化即写入统一配置


    def analyze_page(self):
        """读取 URL、持久化配置并启动后台线程分析网页、生成链接预览。

        前置：URL 非空且为 http(s)；会先把本次 URL / 线程数写入 .crawlerrc。
        运行参数在点击时刻快照为 CrawlPolicy 传给引擎（每次点击读取当时 UI 值）。
        """
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("输入错误", "请输入网页 URL")
            return
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
            self.url_entry.delete(0, tk.END)
            self.url_entry.insert(0, url)
        self._persist_rc()  # 记录本次使用的 URL / 线程数
        self.max_preview_cache = self._read_max_preview_cache()  # 主线程读取，供子线程预览缓存使用

        self._set_buttons("analyzing")
        self._ui_log(f"开始分析网页: {url}")
        policy = CrawlPolicy.from_config(CrawlerConfig.from_mixin(self))
        threading.Thread(
            target=self.engine.analyze, args=(url, policy), daemon=True
        ).start()


    def download_selected(self):
        """下载当前勾选的图片：重置运行期状态、启动后台并发下载线程。

        stop_event 的复位已移入 engine.download 首句（时序等价）；复用预览阶段
        已抓取的字节（避免重复下载）；单张失败不影响整体，结束后由引擎在
        finally 中复位状态。
        """
        selected = self._selected_urls()
        if not selected:
            messagebox.showwarning("无选中", "请至少勾选一张图片。")
            return
        save_path = self.save_dir.get()
        try:
            os.makedirs(save_path, exist_ok=True)
        except OSError as e:
            messagebox.showwarning("路径错误", f"无法创建保存目录：{e}")
            return

        # 重置运行期状态（保留日志上下文，仅清空缩略图与进度）
        self._ui_progress(0)
        self.percent_label.config(text="0%")
        self.stats_label.config(text="速度 -- · ETA -- · 已下载 0 B")
        self.accumulator.reset()
        self._clear_thumbnails()
        self._set_buttons("downloading")
        self.notebook.select(self.thumb_tab)
        self._ui_log(f"开始下载选中的 {len(selected)} 张图片...")

        policy = CrawlPolicy.from_config(CrawlerConfig.from_mixin(self))
        threading.Thread(
            target=self.engine.download, args=(selected, save_path, policy),
            daemon=True,
        ).start()


    def stop_crawl(self):
        """请求停止当前抓取/下载：委托引擎置位停止信号，并切换 UI 回可操作状态。

        预览阶段引擎会取消预览线程池、UI 回到可下载；下载阶段由 worker 在下一轮
        stop_check 处自然退出。重新分析前由 engine.analyze 复位 stop_event。
        """
        self.engine.request_stop()
        self._ui_log("用户请求停止...")
        if self.run_mode != "downloading":
            self._set_buttons("ready")

    # ---------------------------------------------------- 配置存取
