"""爬虫编排（纯函数层）：把 CrawlMixin 中可独立测试的计算逻辑抽出来。

本模块：

  - 不依赖 tkinter，也不直接触碰任何锁 / 队列 / 线程 / GUI 控件；
  - 顶层只导入标准库（os / re / urllib.parse），`crawler_core` 与 `bs4`
    采用「函数内惰性导入」—— 这样即使运行环境没有 bs4 / requests
    （第三方依赖），本模块也能被成功 import，且完全不依赖 Tk；
  - 所有公开函数都是「纯计算」或「纯查表」：不发起网络请求、不读写 Tk 控件、
    不创建线程。对应的有测试价值逻辑均可被单测直接覆盖。

函数与 CrawlMixin 原始内联逻辑的对应关系，见各函数 docstring 的
「抽自 …」一节。重构说明见 ADR-D9。
"""

import os
import re
from urllib.parse import urlparse

# 与 CrawlMixin._download_worker 中文件名非法字符清理规则严格一致。
_ILLEGAL_CHAR_RE = re.compile(r'[\\/*?:"<>|]')


def plan_download_tasks(img_urls, save_dir, resume):
    """为一批图片 URL 预先分配落盘文件路径，返回 [(img_url, idx, filepath), ...]。

    与 CrawlMixin._download_worker 中原先内联的文件名规划逻辑严格一致：
      - resume=True：使用 URL path 中的原始文件名（经非法字符替换），不重编号，
        以支持断点续传；若文件名为空则回退为 image_{idx}.jpg；
      - resume=False：委托 crawler_core.get_unique_filename 做「去重 + 重编号」，
        与旧行为一致。

    返回值中 filepath = os.path.join(save_dir, filename)，顺序与原 img_urls 一致，
    与并发下载时按 (u, i, fp) 提交线程池的约定完全对齐。

    注意：resume=False 分支会调用 crawler_core.get_unique_filename，后者会检测
    save_dir 下是否已存在同名文件（读取文件系统），因此该分支并非严格无 IO；
    但 resume=True 分支是完全纯粹的（仅依赖标准库）。crawler_core 仅在
    resume=False 时惰性导入一次（循环外、受 if 守卫），故 resume=True 路径
    无需任何第三方依赖即可单测。

    抽自 CrawlMixin._download_worker：
        tasks = []
        for idx, img_url in enumerate(img_urls):
            base = os.path.basename(urlparse(img_url).path)
            if resume:
                safe = re.sub(r'[\\/*?:"<>|]', "_", base) or f"image_{idx}.jpg"
                filename = safe
            else:
                filename = crawler_core.get_unique_filename(save_dir, base, idx)
            tasks.append((img_url, idx, os.path.join(save_dir, filename)))

    Args:
        img_urls: 图片 URL 列表（顺序即下载顺序）。
        save_dir: 保存目录（绝对或相对路径）。
        resume: 是否断点续传模式。
    Returns:
        list of (img_url, idx, filepath)。
    """
    # resume=False 才需要 crawler_core 去做重去重，故用 if 守卫惰性导入一次
    # （放在循环外，避免每轮迭代重复 import 语句）；resume=True 分支纯标准库，
    # 永远不触碰 crawler_core，因此无需任何第三方依赖即可单测。
    if not resume:
        import crawler_core

    tasks = []
    for idx, img_url in enumerate(img_urls):
        base = os.path.basename(urlparse(img_url).path)
        if resume:
            safe = _ILLEGAL_CHAR_RE.sub("_", base) or f"image_{idx}.jpg"
            filename = safe
        else:
            filename = crawler_core.get_unique_filename(save_dir, base, idx)
        tasks.append((img_url, idx, os.path.join(save_dir, filename)))
    return tasks


def resolve_from_preview_cache(cache, url):
    """在预览字节缓存中查找某 URL 已抓取的原始字节。

    命中返回 bytes，未命中返回 None。纯查表，不触碰锁 / 队列 / 线程 / GUI。
    调用方（Mixin）负责在 preview_cache_lock 保护下调用本函数，并据此决定
    “复用字节”还是“重新下载”。

    抽自 CrawlMixin._download_worker：
        with self.preview_cache_lock:
            raw = self.preview_cache.get(img_url)

    Args:
        cache: 预览字节缓存（dict[url, bytes]），由调用方持有并加锁保护。
        url: 待查询的图片 URL。
    Returns:
        缓存中的字节，或 None。
    """
    return cache.get(url)


def new_preview_counter():
    """构造预览进度计数器，初始 done/ok/skip 全为 0。

    抽自 CrawlMixin._fetch_previews_blocking：
        counter = {"done": 0, "ok": 0, "skip": 0}
    """
    return {"done": 0, "ok": 0, "skip": 0}


def record_preview_result(counter, ok):
    """根据单张预览结果累加计数，并返回 (done, ok, skip) 三元组供上报。

    - ok=True 表示该图成功抓取到字节（缩略图可生成）；
    - ok=False 表示抓取失败 / 超限被跳过。

    纯计算（仅对传入的 counter dict 做确定性累加），不触碰锁 / 队列 / 线程。
    调用方负责在 counter_lock 保护下调用本函数，读取返回三元组后向 ui_queue 上报。

    抽自 CrawlMixin._preview_one：
        with counter_lock:
            counter["done"] += 1
            if raw is not None:
                counter["ok"] += 1
            else:
                counter["skip"] += 1
            done, ok, skip = counter["done"], counter["ok"], counter["skip"]
        self.ui_queue.put(("preview_progress", (done, total, ok, skip)))

    Args:
        counter: new_preview_counter() 产出的计数器 dict。
        ok: 该张预览是否成功拿到字节。
    Returns:
        (done, ok, skip) 累加后的当前三元组。
    """
    counter["done"] += 1
    if ok:
        counter["ok"] += 1
    else:
        counter["skip"] += 1
    return counter["done"], counter["ok"], counter["skip"]


def parse_page_images(html, base_url):
    """解析网页 HTML，返回 (image_urls, blocked_flag)。

    - image_urls：经 crawler_core.extract_image_urls 去重、补全绝对地址后的图片链接；
    - blocked_flag：crawler_core.looks_blocked(html) 识别到的“软封锁/验证页”标志。

    这是分析流程中「抓取后处理」的纯组合层：给定已抓取的 html 文本与页面基准 URL，
    把两个已在 crawler_core 中可单测的纯函数组合成上层需要的 (urls, blocked) 结果。
    不发起网络请求、不碰 GUI / 线程 / 锁。

    抽自 CrawlMixin._analyze_worker：
        if crawler_core.looks_blocked(resp.text):
            self._ui_log("⚠️ 疑似被反爬拦截（返回验证/拦截页），解析结果可能不完整。")
        soup = BeautifulSoup(resp.text, "html.parser")
        urls = crawler_core.extract_image_urls(soup, url)
        ...
        if not urls:
            self._ui_log("未找到任何图片链接。")
            self._ui_state("idle")
            return

    Args:
        html: 已抓取的网页 HTML 文本（str）。
        base_url: 页面基准 URL，用于把相对链接补全为绝对地址。
    Returns:
        (image_urls: list[str], blocked_flag: bool)。
    """
    # 惰性导入：解析依赖 bs4，仅在调用时引入，避免本模块顶层依赖第三方包。
    import crawler_core
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    urls = crawler_core.extract_image_urls(soup, base_url)
    blocked = crawler_core.looks_blocked(html)
    return urls, blocked
