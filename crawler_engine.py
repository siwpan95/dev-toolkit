"""CrawlerEngine：爬取/下载的无界面核心（tkinter-free）。

把原 CrawlMixin 中的子线程工作流（_analyze_worker / _fetch_previews_blocking /
_preview_one / _download_worker）迁为可独立构造、可 headless 运行的引擎类：

  - 事件出口走 ``crawl_events.CrawlEvents`` 协议（缺省 NullCrawlEvents，无 UI 也可跑）；
  - 统计走 ``stats_core.StatAccumulator``（缺省自建）；
  - preview_cache / preview_cache_lock 以引用注入共享（GUI 侧 _cache_preview 写、
    引擎读/清），引擎不独占所有权；
  - 运行参数经 ``config_schema.CrawlPolicy`` 按操作传入（analyze/download 各带一份），
    不在构造期固化，保证「每次点击读取当时 UI 值」的旧行为不变；
  - stop_event / preview_executor 由引擎自管（原 app.py 共享状态迁入）。

行为契约：与 v15.0 逐字节等价（日志文案、ui_queue 消息形状、stop/清理时序均不变）。

本模块禁止 import tkinter / app / crawl / stats / config / theme。
crawler_core 一律以「import crawler_core + 模块属性访问」使用——测试通过
``crawler_core.fetch_image_bytes = fake`` 做 monkeypatch，from-import 会绑定
旧引用导致补丁静默失效。
"""

import os
import random
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import crawler_core
import crawl_orchestration
from constants import (
    PREVIEW_MAX_BYTES,
    MIN_PREVIEW_CONCURRENCY,
    MAX_PREVIEW_CONCURRENCY,
)
from crawl_events import NullCrawlEvents
from stats_core import StatAccumulator, format_size


class CrawlerEngine:
    """无界面爬取/下载引擎：子线程工作流的唯一宿主。

    共享状态契约：
      events              : CrawlEvents        — 事件出口（GUI 注入 GuiCrawlEvents；缺省 no-op）
      accumulator         : StatAccumulator    — 运行期统计（GUI 注入共享实例；缺省自建）
      preview_cache       : OrderedDict        — 预览字节缓存（引用共享，GUI 写 / 引擎读清）
      preview_cache_lock  : threading.Lock     — 保护 preview_cache 的跨线程读写
      stop_event          : threading.Event    — 停止信号（引擎自管，原 app.py 共享状态迁入）
      preview_executor    : ThreadPoolExecutor | None — 正在运行的预览线程池（供停止时取消）
    """

    def __init__(self, events=None, accumulator=None,
                 preview_cache=None, preview_cache_lock=None):
        self.events = events if events is not None else NullCrawlEvents()
        self.accumulator = accumulator if accumulator is not None else StatAccumulator()
        self.preview_cache = preview_cache if preview_cache is not None else OrderedDict()
        self.preview_cache_lock = (
            preview_cache_lock if preview_cache_lock is not None else threading.Lock()
        )
        # 用于“停止”信号的线程安全事件（下载与预览抓取共用；原 app.py 共享状态）
        self.stop_event = threading.Event()
        # 正在运行的预览线程池（供停止时取消；原 app.py 共享状态）
        self.preview_executor = None

    # ---------------------------------------------------- 分析主流程（子线程）

    def analyze(self, url, policy):
        """后台分析线程：抓取网页、解析图片链接、并发生成预览。

        参数经 CrawlPolicy 按本次操作传入（点击时刻的 UI 快照），不读取任何控件。
        结果经 events 上报，不直触 Tk。
        """
        # 新一轮分析前清空停止信号（修复：上一次预览“停止”后 stop_event 未复位，
        # 导致再次“分析网页”时首轮即 break、生成 0 张预览的二次假死）
        self.stop_event.clear()
        # v2 增强配置：代理池 / UA 轮换 / robots 遵守
        proxies = policy.proxy_list() if policy.proxy else []
        rotator = crawler_core.ProxyRotator(proxies) if proxies else None
        use_ua = policy.use_ua_rotation
        respect_robots = policy.respect_robots
        checker = crawler_core.RobotsChecker() if respect_robots else None

        # 复用 Session 以享受连接池 + 自动重试，提升抓取稳定性与性能
        session = crawler_core.build_session()
        try:
            if checker is not None and not checker.can_fetch(url):
                self.events.log(
                    "robots.txt 禁止抓取该页面，已跳过（可在「选项」关闭“遵守 robots.txt”）。"
                )
                self.events.state("idle")
                return
            page_proxies = rotator.next() if rotator else None
            headers = crawler_core.make_request_headers(
                user_agent=None if use_ua else crawler_core.DEFAULT_HEADERS["User-Agent"]
            )
            resp = session.get(url, timeout=20, proxies=page_proxies, headers=headers)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding
            # 软封锁识别：HTTP 200 但返回验证/拦截页，解析结果可能不完整
            urls, blocked = crawl_orchestration.parse_page_images(resp.text, url)
            if blocked:
                self.events.log(
                    "⚠️ 疑似被反爬拦截（返回验证/拦截页），解析结果可能不完整。"
                )
            if not urls:
                self.events.log("未找到任何图片链接。")
                self.events.state("idle")
                return
            self.events.log(f"发现 {len(urls)} 张图片，正在生成缩略图预览...")
            # 清空上一轮预览缓存与缩略图映射（加锁保护跨线程访问）
            with self.preview_cache_lock:
                self.preview_cache.clear()
            self.events.links(urls)
            self.events.state("previewing")
            gen_ok, gen_skip = self._fetch_previews_blocking(
                urls, session, headers, rotator, url
            )
            self.events.state("ready")
            if self.stop_event.is_set():
                self.events.log(
                    f"已停止预览（已生成 {gen_ok} 张 · 跳过 {gen_skip} 张）。"
                )
            else:
                self.events.log(
                    f"预览完成（已生成 {gen_ok} 张 · 跳过 {gen_skip} 张）。"
                    f"请在「图片链接」页勾选要下载的项，然后点「下载选中」。"
                )
        except requests.exceptions.RequestException as e:
            self.events.log(f"网络请求错误: {e}")
            self.events.state("idle")
        except Exception as e:
            self.events.log(f"发生异常: {e}")
            self.events.state("idle")
        finally:
            session.close()

    # ---------------------------------------------------- 预览抓取（子线程）

    def _fetch_previews_blocking(self, urls, session, headers=None, rotator=None, referer=None):
        """并发抓取每张图的原始字节用于缩略图预览；可被停止信号取消。

        返回 (gen_ok, gen_skip)：成功生成缩略图的数量、因抓取失败/超限而跳过的数量。
        每完成一张（成功或失败）通过 events.preview_progress(done, total, ok, skip) 上报，
        主线程据此刷新「正在生成预览 N/M · 已生成 X · 跳过 Y」；与下载期统计互不干扰。
        headers / rotator / referer 用于增强请求（UA 轮换、代理、防盗链 Referer）。
        """
        total = len(urls)
        counter = crawl_orchestration.new_preview_counter()
        counter_lock = threading.Lock()
        max_p = min(MAX_PREVIEW_CONCURRENCY, max(MIN_PREVIEW_CONCURRENCY, total))
        ex = ThreadPoolExecutor(max_workers=max_p)
        self.preview_executor = ex
        # 先发送 0/total/0/0，让进度条立即进入预览态
        self.events.preview_progress(0, total, 0, 0)
        try:
            futures = [
                ex.submit(
                    self._preview_one, u, session, counter, counter_lock, total,
                    headers, rotator, referer,
                )
                for u in urls
            ]
            for _ in as_completed(futures):
                if self.stop_event.is_set():
                    ex.shutdown(wait=False, cancel_futures=True)
                    break
        finally:
            ex.shutdown(wait=True)
            self.preview_executor = None
        return counter["ok"], counter["skip"]

    def _preview_one(self, url, session, counter, counter_lock, total,
                     headers=None, rotator=None, referer=None):
        if self.stop_event.is_set():
            return
        raw = None
        try:
            proxies = rotator.next() if rotator else None
            h = headers or crawler_core.make_request_headers(referer=referer)
            raw = crawler_core.fetch_image_bytes(
                url,
                session=session,
                headers=h,
                proxies=proxies,
                stop_check=self.stop_event.is_set,
                max_bytes=PREVIEW_MAX_BYTES,
                timeout=15,
                retries=2,
                backoff=0.5,
            )
        except Exception:
            pass  # 抓取失败/超限则保留空框，不影响整体
        if raw is not None:
            self.events.preview(url, raw)
        with counter_lock:
            done, ok, skip = crawl_orchestration.record_preview_result(
                counter, raw is not None
            )
        self.events.preview_progress(done, total, ok, skip)

    # ---------------------------------------------------- 下载主流程（子线程）

    def download(self, img_urls, save_dir, policy):
        """后台下载线程：并发抓取 img_urls 到 save_dir，复用预览字节、遵守 robots 与礼貌延时。

        负责单图失败隔离、断点续传、统计计数；完成后在 finally 复位运行期状态。
        不直触 Tk 控件，结果经 events 回传主线程。
        """
        # 清空停止信号（原 download_selected 入口的 stop_event.clear()，
        # 迁入引擎首句：语义仍是「本轮下载开始前复位停止信号」，时序等价——
        # 原调用点与线程启动之间没有任何 stop_event 读取方）
        self.stop_event.clear()
        # v2 增强配置：代理池 / UA 轮换 / robots 遵守 / 断点续传 / 礼貌延时
        proxies = policy.proxy_list() if policy.proxy else []
        rotator = crawler_core.ProxyRotator(proxies) if proxies else None
        use_ua = policy.use_ua_rotation
        respect_robots = policy.respect_robots
        checker = crawler_core.RobotsChecker() if respect_robots else None
        resume = policy.resume
        delay_lo, delay_hi = policy.delay_range()

        # 复用 Session 以享受连接池 + 自动重试，提升并发性能与稳定性
        session = crawler_core.build_session()
        max_workers = policy.workers
        try:
            self.accumulator.start_run(len(img_urls))

            self.events.progress_max(len(img_urls))

            # 主线程预先分配文件名，避免并发写同一文件（竞态）
            #   resume=True 时用原始文件名以便断点续传（不重编号）；
            #   resume=False 时去重重编号（与旧行为一致）。
            #   文件名规划逻辑已抽到 crawl_orchestration.plan_download_tasks（纯函数）。
            tasks = crawl_orchestration.plan_download_tasks(
                img_urls, save_dir, resume
            )

            def worker(img_url, idx, filepath):
                try:
                    # 礼貌延时：模拟人工节奏，降低被打封的概率
                    if delay_hi > 0:
                        time.sleep(random.uniform(delay_lo, delay_hi))
                    # 遵守 robots.txt：禁止则跳过该图（不计入成功）
                    if checker is not None and not checker.can_fetch(img_url):
                        self.events.log(
                            f"[{idx + 1}/{len(img_urls)}] robots.txt 禁止: 跳过"
                        )
                        return
                    proxies_now = rotator.next() if rotator else None
                    headers = crawler_core.make_request_headers(
                        referer=img_url,
                        user_agent=None if use_ua
                        else crawler_core.DEFAULT_HEADERS["User-Agent"],
                    )
                    with self.preview_cache_lock:
                        raw = crawl_orchestration.resolve_from_preview_cache(
                            self.preview_cache, img_url
                        )
                    if raw is not None:
                        # 复用分析阶段已抓取的字节，避免重复下载
                        with open(filepath, "wb") as f:
                            f.write(raw)
                        written = len(raw)
                    else:
                        written = crawler_core.download_image(
                            img_url,
                            filepath,
                            session=session,
                            headers=headers,
                            proxies=proxies_now,
                            stop_check=self.stop_event.is_set,
                            progress_callback=self.accumulator.add_live,
                            resume=resume,
                        )
                    # 按真实格式修正扩展名（应对 URL 无扩展名 / 扩展名不准）
                    filepath = crawler_core.ensure_ext_by_magic(filepath, img_url)
                    self.events.log(
                        f"[{idx + 1}/{len(img_urls)}] 下载成功: "
                        f"{os.path.basename(filepath)}"
                    )
                    # 投递缩略图给主线程（不在此处创建 PhotoImage，避免跨线程）
                    self.events.thumb(filepath)
                    # 成功数 / 准确字节 / 实时字节三者在同一把锁内一并累加
                    # （缓存复用路径也计入实时显示，保持总览与“已下载”一致）
                    self.accumulator.record_success(written)
                except InterruptedError:
                    self.events.log(
                        f"[{idx + 1}/{len(img_urls)}] 已停止: "
                        f"{os.path.basename(filepath)}"
                    )
                except Exception as e:  # 单张失败不影响整体
                    self.events.log(
                        f"[{idx + 1}/{len(img_urls)}] 失败: "
                        f"{os.path.basename(filepath)} - {e}"
                    )
                finally:
                    completed = self.accumulator.mark_completed()
                    self.events.progress(completed)

            stopped = False
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(worker, u, i, fp)
                    for i, (u, _, fp) in enumerate(tasks)
                ]
                for _ in as_completed(futures):
                    if self.stop_event.is_set():
                        stopped = True
                        executor.shutdown(wait=False, cancel_futures=True)
                        break

            snap = self.accumulator.snapshot()
            final_success = snap.success
            final_total = snap.total
            final_bytes = snap.bytes_total
            if stopped:
                self.events.log(
                    f"已停止。成功 {final_success}/{final_total} 张，"
                    f"已下载 {format_size(final_bytes)}。"
                )
            else:
                self.events.log(
                    f"下载完成。成功 {final_success}/{final_total} 张，"
                    f"合计 {format_size(final_bytes)}。"
                )
        except requests.exceptions.RequestException as e:
            self.events.log(f"网络请求错误: {e}")
        except Exception as e:
            self.events.log(f"发生异常: {e}")
        finally:
            session.close()
            with self.preview_cache_lock:
                self.preview_cache.clear()  # 释放预览字节缓存，节省内存
            self.events.state("ready")
            self.stop_event.clear()

    # ---------------------------------------------------- 停止

    def request_stop(self):
        """请求停止当前抓取/下载：置位 stop_event 并取消预览线程池（若在跑）。

        与原 stop_crawl 的逻辑半边等价：原实现只在 run_mode != "downloading" 时
        取消 preview_executor；而 preview_executor 在下载期间恒为 None——
        _fetch_previews_blocking 的 finally 保证退出预览阶段时已置回 None，
        下载流程从不赋值该字段。故「非 None 才 shutdown」≡ 原 run_mode 守卫，
        且本方法不读任何 UI 状态，保持引擎 tkinter-free。
        UI 侧的日志与按钮切换仍由 CrawlMixin.stop_crawl 负责（主线程）。
        """
        self.stop_event.set()
        if self.preview_executor is not None:
            try:
                self.preview_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
