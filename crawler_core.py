"""图片爬虫核心逻辑（无 GUI、无可变全局状态，便于测试与线程安全调用）。

本模块只依赖 requests / beautifulsoup4 / 标准库，不引入 tkinter，
因此可以在子线程中安全调用，也方便写单元测试。

v2 增强（联网调研后落地的最佳实践）：
  - 图片源解析覆盖更广：OG / Twitter / itemprop / link[image_src]、JSON-LD
    结构化数据、SVG <image>、<video poster>、更多懒加载属性、<a href> 图片直链；
  - 反爬与礼貌抓取：User-Agent 轮换池、完整请求头（含 Referer）、
    可选 robots.txt 尊重、软封锁（200 但返回“验证人机”页）识别；
  - 代理支持：单代理 / 代理池轮换（带健康冷却）；
  - 连接池 + 自动重试（urllib3 Retry）复用；
  - 断点续传（Range）与按魔数修正扩展名（应对 URL 无扩展名或扩展名不准）。
"""

import json
import os
import random
import re
import threading
import time

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser
from urllib3.util.retry import Retry

# ---------------------------------------------------------------------------
# 可调参数（集中管理，方便后续扩展配置界面）
# ---------------------------------------------------------------------------
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}
REQUEST_TIMEOUT = 20          # 单次请求超时（秒）
CHUNK_SIZE = 8192            # 分块下载大小（字节）
MAX_FILE_BYTES = 20 * 1024 * 1024  # 单图体积上限 20MB，超过则跳过
RETRY = 3                    # 下载失败重试次数
RETRY_BACKOFF = 1.0          # 重试退避基数（秒），第 n 次等待 backoff*n
POLITE_DELAY = 0.3           # 两张图之间的礼貌间隔（秒）下限（兼容旧配置）
ROBOT_AGENT = "ImageCrawlerBot/1.0 (+https://example.com/crawler; respectful)"

# 真实浏览器 UA 池：轮换以降低被单一 UA 识别为爬虫的概率
USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36",
)

IMAGE_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".avif", ".ico"
)
# 匹配 CSS 中的 url(...)，排除 data: 内联资源
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(?!data:)(.*?)\1\s*\)")
# JSON-LD 中视为图片的字段名（小写比对）
_JSONLD_IMAGE_KEYS = {
    "image", "imageurl", "thumbnailurl", "contenturl", "thumbnail", "logo"
}
# 软封锁页常见文案（命中即视为被反爬拦截，交由上层处理）
_BLOCK_MARKERS = (
    "access denied", "verify you are human", "captcha", "unusual traffic",
    "robot check", "are you a robot", "enable javascript and cookies to continue",
    "请先验证", "人机验证", "访问过于频繁",
)


def rotate_user_agent():
    """从内置 UA 池中随机返回一个 User-Agent 字符串。"""
    return random.choice(USER_AGENTS)


def make_request_headers(referer=None, user_agent=None):
    """构造一套贴近真实浏览器的请求头。

    - User-Agent 默认随机轮换（可显式指定以固定）；
    - 声明可接受的图片格式（avif/webp/png/svg 等），提高直链成功率；
    - 传入 referer 时附带来源页（很多图片 CDN 会校验 Referer 防盗链）。
    """
    ua = user_agent or rotate_user_agent()
    headers = {
        "User-Agent": ua,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/png,image/svg+xml,*/*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def build_session(proxies=None, retry_total=RETRY, backoff=RETRY_BACKOFF,
                  pool_connections=10, pool_maxsize=20, user_agent=None):
    """构造一个带「连接池 + 自动重试」的 requests.Session。

    - 通过 HTTPAdapter 挂载 urllib3 Retry：对 429/5xx 自动退避重试；
    - pool_connections / pool_maxsize 提升并发复用效率；
    - proxies 为 {"http":..,"https":..} 或 None（也可在每次请求时单独传入以轮换）。
    """
    session = requests.Session()
    retry = Retry(
        total=retry_total,
        connect=retry_total,
        read=retry_total,
        status=retry_total,
        backoff_factor=backoff,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "HEAD"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=pool_connections,
        pool_maxsize=pool_maxsize,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    if proxies:
        session.proxies.update(proxies)
    session.headers.update(make_request_headers(user_agent=user_agent))
    return session


# ---------------------------------------------------------------------------
# 图片源解析
# ---------------------------------------------------------------------------

def is_image_url(url):
    """通过扩展名严格判断是否为图片链接（排除 data: 内联资源）。"""
    if not url or url.startswith("data:"):
        return False
    path = urlparse(url).path.lower()
    return path.endswith(IMAGE_EXTENSIONS)


def parse_srcset(srcset, prefer_largest=False):
    """解析 srcset 属性，返回 URL 列表。

    srcset 形如 "img-320.jpg 320w, img-640.jpg 640w, img-1x.jpg"。
    - 默认返回全部候选（逗号分隔，取每个候选首个空白前的 URL）；
    - prefer_largest=True 时只返回“分辨率最高”的那张（按 w 描述符，
      其次按 x 描述符估算），适合只想抓原图的场景。
    """
    if not srcset:
        return []
    candidates = []  # (url, weight)
    for part in srcset.split(","):
        part = part.strip()
        if not part:
            continue
        tokens = part.split()
        url = tokens[0]
        if not url:
            continue
        weight = 1
        if len(tokens) > 1:
            desc = tokens[1].lower()
            try:
                if desc.endswith("w"):
                    weight = int(desc[:-1])
                elif desc.endswith("x"):
                    weight = int(float(desc[:-1]) * 100)  # 2x -> 200
            except (ValueError, TypeError):
                weight = 1
        candidates.append((url, weight))
    if prefer_largest:
        if not candidates:
            return []
        return [max(candidates, key=lambda c: c[1])[0]]
    return [u for u, _ in candidates]


def extract_css_urls(css):
    """从 CSS 文本中提取 background-image: url(...) 里的图片地址。"""
    if not css:
        return []
    return [m.group(2) for m in CSS_URL_RE.finditer(css)]


def _iter_jsonld_images(data):
    """递归收集 JSON-LD 中明确标注为图片的字符串 URL。"""
    out = []
    if isinstance(data, dict):
        for key, value in data.items():
            kl = key.lower()
            if kl in _JSONLD_IMAGE_KEYS and isinstance(value, str) \
                    and value.startswith(("http://", "https://")):
                out.append(value)
            elif isinstance(value, (dict, list)):
                out.extend(_iter_jsonld_images(value))
        graph = data.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                out.extend(_iter_jsonld_images(item))
    elif isinstance(data, list):
        for item in data:
            out.extend(_iter_jsonld_images(item))
    return out


def extract_image_urls(soup, base_url):
    """从 BeautifulSoup 对象中提取所有图片 URL（已去重、已补全为绝对地址）。

    覆盖来源分两类：
      - heuristic（需扩展名启发式过滤）：<img> 标准/懒加载属性、srcset、
        <picture><source>、CSS background-image、<a href> 图片直链；
      - trusted（语义明确，不做扩展名过滤）：Open Graph / Twitter / itemprop
        / <link rel=image_src>、JSON-LD、SVG <image>、<video poster>。
    返回排序后的列表，便于稳定去重与测试断言。
    """
    heuristic = set()
    trusted = set()

    # 1) <img> 标准 + 懒加载属性 + srcset
    for img in soup.find_all("img"):
        for attr in (
            "src", "data-src", "data-original", "data-lazy-src",
            "data-srcset", "data-lazy-srcset", "data-lazy", "data-url",
        ):
            val = img.get(attr)
            if val and val.strip():
                heuristic.add(urljoin(base_url, val.strip()))
        srcset = img.get("srcset") or img.get("data-srcset")
        if srcset:
            for u in parse_srcset(srcset):
                heuristic.add(urljoin(base_url, u))

    # 2) <picture><source> 的 srcset / data-srcset（响应式图片）
    for source in soup.find_all("source"):
        srcset = source.get("srcset") or source.get("data-srcset")
        if srcset:
            for u in parse_srcset(srcset):
                heuristic.add(urljoin(base_url, u))

    # 3) 行内 style 与 <style> 块中的 CSS background-image
    for tag in soup.find_all(style=True):
        for u in extract_css_urls(tag.get("style")):
            heuristic.add(urljoin(base_url, u))
    for style in soup.find_all("style"):
        if style.string:
            for u in extract_css_urls(style.string):
                heuristic.add(urljoin(base_url, u))

    # 4) Open Graph / Twitter / itemprop / <link rel=image_src>
    for meta in soup.find_all("meta"):
        prop = (meta.get("property") or "").lower()
        name = (meta.get("name") or "").lower()
        itemprop = (meta.get("itemprop") or "").lower()
        content = meta.get("content")
        if not content:
            continue
        if prop.startswith("og:image") or name.startswith("twitter:image") \
                or itemprop == "image":
            trusted.add(urljoin(base_url, content.strip()))
    for link in soup.find_all("link", rel="image_src"):
        href = link.get("href")
        if href:
            trusted.add(urljoin(base_url, href.strip()))

    # 5) JSON-LD 结构化数据中的图片
    for script in soup.find_all("script", type="application/ld+json"):
        if not script.string:
            continue
        try:
            data = json.loads(script.string)
        except (ValueError, TypeError):
            continue
        for u in _iter_jsonld_images(data):
            trusted.add(urljoin(base_url, u))

    # 6) SVG <image href> 与 <video poster>
    for img in soup.find_all("image"):
        for attr in ("href", "xlink:href",
                     "{http://www.w3.org/1999/xlink}href"):
            v = img.get(attr)
            if v and v.strip():
                trusted.add(urljoin(base_url, v.strip()))
                break
    for video in soup.find_all("video"):
        poster = video.get("poster")
        if poster and poster.strip():
            trusted.add(urljoin(base_url, poster.strip()))

    # 7) <a href> 直接指向图片文件（启发式，受扩展名过滤）
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href and not href.startswith(("javascript:", "#", "mailto:")):
            heuristic.add(urljoin(base_url, href.strip()))

    filtered = {u for u in heuristic if is_image_url(u)}
    return sorted(trusted | filtered)


def looks_blocked(html):
    """粗略识别“软封锁”页：HTTP 200 但内容是验证/拦截页而非正常内容。"""
    if not html:
        return False
    text = html.lower()
    return any(marker in text for marker in _BLOCK_MARKERS)


# ---------------------------------------------------------------------------
# 代理池轮换 + robots.txt 检查
# ---------------------------------------------------------------------------

class ProxyRotator:
    """代理池轮换器：支持单代理、代理列表轮换，并对失败代理做短暂冷却。

    next() 返回 {"http": proxy, "https": proxy} 或 None（无代理时）。
    同一 Session 可在每次请求时传入不同 proxies 以实现按请求轮换。
    """

    def __init__(self, proxies=None, cooldown=30):
        self.cooldown = cooldown
        self._proxies = self._normalize(proxies)
        self._fail = {}  # proxy_url -> 冷却截止时间戳
        self._lock = threading.Lock()

    @staticmethod
    def _normalize(proxies):
        if not proxies:
            return []
        if isinstance(proxies, str):
            proxies = [proxies]
        return [p.strip() for p in proxies if p and p.strip()]

    def next(self):
        """返回下一次请求应使用的代理字典 {"http": proxy, "https": proxy}。

        轮换与冷却逻辑：
        - 代理池来自构造参数 `proxies`（单代理字符串 / 字符串列表 / 已列表化）；
          池为空（未配置代理）时返回 ``None``；
        - 优先从「未处于冷却期」的代理中随机选取（冷却由 `report_failure` 设置，
          时长 `cooldown` 秒）；若所有代理都仍在冷却，则退化为全量随机选取，
          避免全部冷却时完全卡死；
        - 返回的字典可被同一次 `requests` 请求的 `proxies=` 参数直接消费，
          实现「按请求轮换」；同一代理对 http / https 同时生效。

        Returns:
            dict: ``{"http": <proxy>, "https": <proxy>}``；无代理时返回 ``None``。

        Note:
            方法内用实例锁保护，可在多线程下安全调用；选取的随机性来自
            `random.choice`，不保证轮询顺序。
        """
        with self._lock:
            now = time.time()
            available = [p for p in self._proxies if self._fail.get(p, 0) <= now]
            if not available:
                available = self._proxies  # 全部冷却中也退化为全量，避免完全卡死
            if not available:
                return None
            pick = random.choice(available)
        return {"http": pick, "https": pick}

    def report_failure(self, proxy_dict):
        if not proxy_dict:
            return
        proxy = proxy_dict.get("http") or proxy_dict.get("https")
        if not proxy:
            return
        with self._lock:
            self._fail[proxy] = time.time() + self.cooldown


class RobotsChecker:
    """基于标准库 urllib.robotparser 的 robots.txt 检查（按域名缓存）。

    设计原则：fail-open——无法获取 robots.txt 时默认允许抓取，
    避免因目标站无 robots 或网络异常而整体中断。
    """

    def __init__(self, user_agent=ROBOT_AGENT):
        self.user_agent = user_agent
        self._cache = {}  # netloc -> RobotFileParser | None
        self._lock = threading.Lock()

    def _parser_for(self, url):
        netloc = urlparse(url).netloc
        if not netloc:
            return None
        with self._lock:
            if netloc in self._cache:
                return self._cache[netloc]
        rp = None
        try:
            robots_url = f"{urlparse(url).scheme}://{netloc}/robots.txt"
            candidate = RobotFileParser()
            candidate.set_url(robots_url)
            candidate.read()
            rp = candidate
        except Exception:
            rp = None  # 获取失败 -> fail-open
        with self._lock:
            self._cache[netloc] = rp
        return rp

    def can_fetch(self, url):
        """判断给定 URL 是否允许按 robots.txt 抓取（fail-open 默认放行）。

        行为：
        - 按 URL 的域名查缓存的 `RobotFileParser`（首次访问时抓取并解析
          ``<scheme>://<netloc>/robots.txt``，结果按域名缓存）；
        - 解析 / 抓取失败、或目标站无 robots.txt 时，返回 ``True``（放行），
          遵循 fail-open 原则，避免单站异常中断整批抓取；
        - 解析成功时调用标准库 `RobotFileParser.can_fetch(ua, url)` 判定，
          其中 `ua` 为本实例构造时的 `user_agent`（默认 `ROBOT_AGENT`）。

        Args:
            url (str): 待检查的图片 / 页面 URL。

        Returns:
            bool: 允许抓取返回 ``True``，禁止返回 ``False``；获取或解析异常时
            一律返回 ``True``（fail-open）。

        Note:
            仅当「遵守 robots.txt」开关打开（`CrawlerConfig.respect_robots=True`）
            时，上层才会调用本方法；默认关闭，等效于恒返回 ``True``。
        """
        try:
            rp = self._parser_for(url)
        except Exception:
            return True
        if rp is None:
            return True
        try:
            return rp.can_fetch(self.user_agent, url)
        except Exception:
            return True


# ---------------------------------------------------------------------------
# 文件名 / 魔数修正
# ---------------------------------------------------------------------------

def sniff_image_ext(path):
    """按文件头魔数嗅探真实图片格式，返回小写字扩展名（含点）或 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
    except OSError:
        return None
    if head.startswith(b"\x89PNG"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"GIF8"):
        return ".gif"
    if head.startswith(b"BM"):
        return ".bmp"
    if head.startswith(b"\x00\x00\x01\x00"):
        return ".ico"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return ".webp"
    # AVIF / AVIS：ftyp 后跟品牌
    if len(head) >= 12 and head[4:8] == b"ftyp" and \
            (head[8:12] in (b"avif", b"avis", b"mif1")):
        return ".avif"
    if head.lstrip()[:5].lower() == b"<?xml" or head.lstrip()[:4].lower() == b"<svg":
        return ".svg"
    return None


def ensure_ext_by_magic(filepath, original_url):
    """若落盘文件真实格式与 URL 扩展名不符（或 URL 无扩展名），重命名为正确扩展名。

    返回最终文件路径。仅在能可靠嗅探到格式时才重命名，避免误改。
    """
    sniffed = sniff_image_ext(filepath)
    if not sniffed:
        return filepath
    base, old_ext = os.path.splitext(filepath)
    old_ext = old_ext.lower()
    if old_ext == sniffed:
        return filepath
    # 避免覆盖已有文件
    new_path = f"{base}{sniffed}"
    counter = 1
    while os.path.exists(new_path):
        new_path = f"{base}_{counter}{sniffed}"
        counter += 1
    try:
        os.replace(filepath, new_path)
    except OSError:
        return filepath
    return new_path


def get_unique_filename(save_dir, base_name, index):
    """根据 base_name 生成不冲突的文件名；若已存在则追加 _1/_2 后缀。

    文件名非法字符会被替换为下划线；无有效扩展名时回退为 image_{index}.jpg。
    """
    if not base_name or not is_image_url(base_name):
        base_name = f"image_{index}.jpg"
    name, ext = os.path.splitext(base_name)
    name = re.sub(r'[\\/*?:"<>|]', "_", name)
    candidate = f"{name}{ext}"
    full = os.path.join(save_dir, candidate)
    counter = 1
    while os.path.exists(full):
        candidate = f"{name}_{counter}{ext}"
        full = os.path.join(save_dir, candidate)
        counter += 1
    return candidate


# ---------------------------------------------------------------------------
# 下载 / 抓取字节
# ---------------------------------------------------------------------------

def download_image(
    url,
    filepath,
    headers=None,
    stop_check=None,
    session=None,
    timeout=REQUEST_TIMEOUT,
    max_bytes=MAX_FILE_BYTES,
    retries=RETRY,
    backoff=RETRY_BACKOFF,
    chunk_size=CHUNK_SIZE,
    progress_callback=None,
    proxies=None,
    resume=False,
):
    """下载单张图片到 filepath，成功时返回写入的字节数（int）。

    - 使用 stream + 分块写入，内存友好；
    - stop_check 为可调用对象，返回 True 时立即中断（用于“停止”按钮）；
    - 失败时按 retries 次数指数退避重试；
    - 超过 max_bytes 或响应非图片类型则抛 ValueError 跳过；
    - resume=True 且文件已存在部分内容时，用 Range 头断点续传（服务端不支持时回退为整文件重写）；
    - proxies 可为单次请求指定代理（覆盖 Session 默认代理，实现按请求轮换）；
    - 仅成功的最终一次传输计入返回字节数，重试失败尝试不重复计入。
    """
    headers = headers or DEFAULT_HEADERS
    stop_check = stop_check or (lambda: False)
    requester = session or requests
    last_exc = None

    mode = "wb"
    offset = 0
    if resume and os.path.exists(filepath):
        offset = os.path.getsize(filepath)
        if offset > 0:
            mode = "ab"

    for attempt in range(1, retries + 1):
        if stop_check():
            raise InterruptedError("用户停止")
        try:
            extra = {}
            if offset > 0:
                extra["headers"] = dict(headers, **{"Range": f"bytes={offset}-"})
            with requester.get(
                url, headers=extra.get("headers", headers), stream=True,
                timeout=timeout, proxies=proxies,
            ) as resp:
                # 服务端不支持 Range（返回 200 而非 206）时，从头重写
                if offset > 0 and resp.status_code == 200:
                    mode = "wb"
                    offset = 0
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "")
                cl = resp.headers.get("Content-Length")
                if cl and int(cl) > max_bytes:
                    raise ValueError(f"文件过大 ({int(cl) // 1024}KB)，已跳过")
                if "image" not in content_type and not is_image_url(url):
                    raise ValueError("响应不是图片类型")
                written = 0
                with open(filepath, mode) as f:
                    for chunk in resp.iter_content(chunk_size=chunk_size):
                        if stop_check():
                            raise InterruptedError("用户停止")
                        if chunk:
                            f.write(chunk)
                            written += len(chunk)
                            if written > max_bytes:
                                raise ValueError(f"文件过大 ({written // 1024}KB)，已跳过")
                            if progress_callback:
                                progress_callback(len(chunk))
                return written
        except InterruptedError:
            raise
        except (requests.RequestException, ValueError) as e:
            last_exc = e
            if attempt < retries:
                time.sleep(backoff * attempt)
    raise last_exc


def fetch_image_bytes(
    url,
    headers=None,
    stop_check=None,
    session=None,
    timeout=REQUEST_TIMEOUT,
    max_bytes=MAX_FILE_BYTES,
    retries=RETRY,
    backoff=RETRY_BACKOFF,
    chunk_size=CHUNK_SIZE,
    proxies=None,
):
    """抓取单张图片的原始字节（用于下载前缩略图预览），返回 bytes。

    与 download_image 逻辑一致（重试 / 中断 / 类型校验 / 体积上限 / 可选代理），
    但返回内存中的 bytes 而非写入文件。超过 max_bytes 时抛 ValueError。
    """
    headers = headers or DEFAULT_HEADERS
    stop_check = stop_check or (lambda: False)
    requester = session or requests
    last_exc = None

    for attempt in range(1, retries + 1):
        if stop_check():
            raise InterruptedError("用户停止")
        try:
            with requester.get(
                url, headers=headers, stream=True, timeout=timeout,
                proxies=proxies,
            ) as resp:
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "")
                cl = resp.headers.get("Content-Length")
                if cl and int(cl) > max_bytes:
                    raise ValueError(f"文件过大 ({int(cl) // 1024}KB)，已跳过")
                if "image" not in content_type and not is_image_url(url):
                    raise ValueError("响应不是图片类型")
                buf = bytearray()
                for chunk in resp.iter_content(chunk_size=chunk_size):
                    if stop_check():
                        raise InterruptedError("用户停止")
                    if chunk:
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise ValueError("文件过大，已跳过预览")
                return bytes(buf)
        except InterruptedError:
            raise
        except (requests.RequestException, ValueError) as e:
            last_exc = e
            if attempt < retries:
                time.sleep(backoff * attempt)
    raise last_exc
