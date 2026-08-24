"""逻辑层 -> 展示层的事件出口（tkinter-free）。

爬取/下载逻辑此前直接 ``self.ui_queue.put((kind, payload))``，把「产生事件」
与「事件如何抵达 Tk 主线程」焊死在一起。本模块把这层出口抽成显式协议：

  - ``CrawlEvents``：逻辑层唯一依赖的事件接口（Protocol，无实现）；
  - ``GuiCrawlEvents``：GUI 实现，每个方法恰好一次 ``ui_queue.put``，零 Tk 访问，
    投递的 (kind, payload) 形状与 ``app._ui_*`` 完全一致，故 ``_poll_ui`` 无需改动；
  - ``NullCrawlEvents``：headless / 纯逻辑单测用，8 个方法全部 no-op。

命名刻意不用 ``on_`` 前缀，以免与 app 侧的消费端回调
（``_on_preview`` / ``_on_preview_progress``）混淆：本模块是「发」，那边是「收」。

本模块禁止 import tkinter / app / crawl，保持可在无显示环境下导入。
"""

from typing import Protocol, runtime_checkable


@runtime_checkable
class CrawlEvents(Protocol):
    """逻辑层向展示层上报的全部事件（结构化契约，非继承基类）。"""

    def log(self, message: str) -> None:
        """追加一行日志文本。"""
        ...

    def progress(self, value: int) -> None:
        """设置进度条当前值。"""
        ...

    def progress_max(self, value: int) -> None:
        """设置进度条最大值。"""
        ...

    def state(self, mode: str) -> None:
        """切换按钮状态机（idle/analyzing/previewing/ready/downloading）。"""
        ...

    def thumb(self, filepath: str) -> None:
        """上报一张已落盘图片，供主线程生成缩略图。"""
        ...

    def links(self, urls: list) -> None:
        """上报解析出的图片链接列表。"""
        ...

    def preview(self, url: str, raw: bytes) -> None:
        """上报某链接的预览原始字节。"""
        ...

    def preview_progress(self, done: int, total: int, ok: int, skip: int) -> None:
        """上报预览抓取进度（已完成 / 总数 / 已生成 / 跳过）。"""
        ...


class GuiCrawlEvents:
    """GUI 实现：只做 ui_queue.put，零 Tk 访问，可在子线程安全调用。

    payload 形状必须与 app 侧 ``_ui_*`` 逐字节一致，否则 ``_poll_ui`` 解包失败。
    """

    def __init__(self, ui_queue):
        self.ui_queue = ui_queue

    def log(self, message):
        self.ui_queue.put(("log", message))

    def progress(self, value):
        self.ui_queue.put(("progress", value))

    def progress_max(self, value):
        self.ui_queue.put(("progress_max", value))

    def state(self, mode):
        self.ui_queue.put(("state", mode))

    def thumb(self, filepath):
        self.ui_queue.put(("thumb", filepath))

    def links(self, urls):
        self.ui_queue.put(("links", urls))

    def preview(self, url, raw):
        self.ui_queue.put(("preview", (url, raw)))

    def preview_progress(self, done, total, ok, skip):
        self.ui_queue.put(("preview_progress", (done, total, ok, skip)))


class NullCrawlEvents:
    """空实现：headless 运行与纯逻辑单测用，8 个方法全部 no-op。"""

    def log(self, message):
        pass

    def progress(self, value):
        pass

    def progress_max(self, value):
        pass

    def state(self, mode):
        pass

    def thumb(self, filepath):
        pass

    def links(self, urls):
        pass

    def preview(self, url, raw):
        pass

    def preview_progress(self, done, total, ok, skip):
        pass
