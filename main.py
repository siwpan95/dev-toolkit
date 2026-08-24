"""图片爬虫入口：构造 Tk 根窗口并启动 ImageCrawlerApp。"""

from app import (
    ImageCrawlerApp,
    THEMES,
    THEME_LABELS,
    MAX_PREVIEW_CACHE,
    MIN_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE_LIMIT,
    CONFIG_PATH,
    _detect_system_dark,
    fetch_image_bytes,
)
import tkinter as tk


if __name__ == "__main__":
    root = tk.Tk()
    ImageCrawlerApp(root)
    root.mainloop()
