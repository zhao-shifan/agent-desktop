# -*- coding: utf-8 -*-
"""小凡智能体 · 工具层（function calling）

模型只决定「要不要用工具、用哪个、传什么参数」；真正干活的是这里：
联网搜索、抓网页、读文件、列目录、执行命令都在本机发生，结果再回灌给模型。
"""
import html
import json
import os
import re
import ast
import subprocess
import sys
import urllib.parse
import urllib.request
import fnmatch
import concurrent.futures
import threading
import time
import socket
import ipaddress
import time

MAX_CHARS = 12000
MAX_ROUNDS = 4          # 一次提问里最多来回几轮工具调用
APP_ROOT = os.path.dirname(os.path.abspath(__file__))

# 部分精简版 Python 没带根证书，优先用 certifi；没有 certifi 时退回系统默认。
# 不再静默降级为"不校验证书"——那等于给中间人攻击开门，让证书错误直接暴露
try:
    import ssl
    try:
        import certifi
        _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        _SSL_CTX = ssl.create_default_context()
except Exception:
    ssl = None
    _SSL_CTX = None

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def _http(url, data=None, headers=None, timeout=25, retries=3):
    hdrs = {"User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs)
    kw = {"context": _SSL_CTX} if _SSL_CTX is not None else {}
    last_err = None
    for attempt in range(max(1, retries)):   # 网络瞬断/代理抖动重试（SSL EOF 等立即失败的错误）
        try:
            with urllib.request.urlopen(req, timeout=timeout, **kw) as r:
                # 限制单次最多读 5MB，防止恶意页面超大响应占内存
                raw, ctype = r.read(5 * 1024 * 1024), r.headers.get("Content-Type", "")
            break
        except Exception as e:
            last_err = e
            # 注意：条件必须是"还有下一次尝试才重试"，否则最后一次失败不 raise，
            # 循环走完后撞未赋值的 ctype 抛 UnboundLocalError（retries=1 时必现，
            # 2026-12-03 方案A测试实证），导致上层把真实 HTTPError 吞掉
            if attempt < max(1, retries) - 1:
                time.sleep(0.6 * (attempt + 1))
            else:
                raise
    m = re.search(r"charset=([\w-]+)", ctype, re.I)
    charset = m.group(1) if m else "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def strip_html(s):
    s = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>|</tr>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def _parse_ddg(page, count):
    out, seen = [], set()
    for m in re.finditer(r'(?is)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page):
        href, title = html.unescape(m.group(1)), strip_html(m.group(2))
        if "uddg=" in href:
            try:
                href = urllib.parse.unquote(re.search(r"uddg=([^&]+)", href).group(1))
            except Exception:
                pass
        if not href.startswith("http") or href in seen or not title:
            continue
        seen.add(href)
        out.append({"title": title, "url": href, "snippet": ""})
        if len(out) >= count:
            break
    snippets = [strip_html(s) for s in
                re.findall(r'(?is)class="result__snippet"[^>]*>(.*?)</a>', page)]
    for i, sn in enumerate(snippets[:len(out)]):
        if sn:
            out[i]["snippet"] = sn[:220]
    return out


def _parse_360(page, count):
    out = []
    for m in re.finditer(r'(?is)<h3[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page):
        href, title = html.unescape(m.group(1)), strip_html(m.group(2))
        if not href.startswith("http") or not title:
            continue
        out.append({"title": title, "url": href, "snippet": ""})
        if len(out) >= count:
            break
    return out


def _parse_bing(page, count):
    out = []
    blocks = re.findall(r'(?is)<li class="b_algo".*?</li>', page)
    for b in blocks:
        mt = re.search(r'(?is)<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', b)
        if not mt:
            continue
        href, title = html.unescape(mt.group(1)), strip_html(mt.group(2))
        if not href.startswith("http") or not title:
            continue
        ms = re.search(r'(?is)<p[^>]*>(.*?)</p>', b)
        out.append({"title": title, "url": href,
                    "snippet": strip_html(ms.group(1)) if ms else ""})
        if len(out) >= count:
            break
    return out


def _parse_baidu(page, count):
    out = []
    for m in re.finditer(r'(?is)<h3[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page):
        href, title = html.unescape(m.group(1)), strip_html(m.group(2))
        if not href.startswith("http") or not title:
            continue
        out.append({"title": title, "url": href, "snippet": ""})
        if len(out) >= count:
            break
    return out


# 免 Key 的多引擎：并发抓取后合并去重，任何一个源挂了都不影响整体
# （2026-12-03 移除 ddg html 源：国内直连常超时，白占一个并发位）
_SEARCH_SOURCES = [
    ("bing", "https://cn.bing.com/search?q=%s&setlang=zh-CN", _parse_bing),
    ("360", "https://www.so.com/s?q=%s", _parse_360),
    ("baidu", "https://www.baidu.com/s?wd=%s", _parse_baidu),
]


def _norm_url(u):
    u = re.sub(r"^https?://", "", u.lower())
    u = re.sub(r"^www\.", "", u)
    return u.rstrip("/").split("#")[0]


def _multi_engine_search(query, count, time_range=None):
    q = urllib.parse.quote(query)
    results, seen = [], set()
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=len(_SEARCH_SOURCES))
    futures = {}
    for name, url, parser in _SEARCH_SOURCES:
        u = url % q
        # 时效筛选：请求阶段拼引擎原生时间参数；不支持的引擎（360）静默跳过
        if time_range:
            extra = _TIME_RANGE_ENGINE.get(name)
            if extra:
                try:
                    u += extra(time_range)
                except Exception:
                    pass
        futures[ex.submit(_http, u, None, None, 8, 1)] = (name, parser)
    # 用 wait 而不是 as_completed：超时只放弃未完成的源，已完成的结果照常收集
    # 单源 8s 不重试 / 整体 10s：搜索只是参考信息，不值得让用户等 20 秒（快优先）
    done, _ = concurrent.futures.wait(futures, timeout=10)
    # 关键：不能让 with 块的 shutdown(wait=True) 等未完成的反爬引擎跑完
    # （之前实测因此卡到 25.9s，10s 上限形同虚设）
    try:
        ex.shutdown(wait=False, cancel_futures=True)
    except TypeError:      # Python < 3.9 无 cancel_futures
        ex.shutdown(wait=False)
    for fut in done:
        name, parser = futures[fut]
        try:
            items = parser(fut.result(), count)
        except Exception:
            continue
        for it in items:
            key = _norm_url(it["url"])
            if not key or key in seen:
                continue
            seen.add(key)
            it["source"] = name
            results.append(it)
            if len(results) >= count * 2:
                break
    return results


def _format_search_items(items):
    """统一结果格式：[{title,url,snippet}]，按说明书的返回契约。"""
    return [{"title": (it.get("title") or "").strip(),
             "url": it.get("url") or "",
             "snippet": (it.get("snippet") or "").strip()[:400]}
            for it in items if it.get("url", "").startswith("http")]


# ---- 方案A：Tavily 简易时间负缓存（不做三态熔断/半开探测，就是简单时间 ban）----
# 依据：trace 2026-12-02 实证 web_search 恒定 25.9s = _http 默认 timeout=25 掐死
# + 0.9s 兜底；且失败无缓存，下一请求重复等 25s。ban 只认 超时/连接失败/5xx，
# 401/400 这类鉴权参数错误绝不 ban（直接抛出让用户检查 key）。
from pathlib import Path as _Path

_TAVILY_BAN_FILE = _Path(APP_ROOT) / "agent_data" / "cache" / "tavily_breaker.json"
_TAVILY_BAN_SECONDS = 600   # 固定 10 分钟


def _tavily_ban_until():
    """读 ban 缓存，返回 ban_until 时间戳（未 ban 返回 0）。文件损坏当无 ban。"""
    try:
        with open(_TAVILY_BAN_FILE, "r", encoding="utf-8") as f:
            return float(json.load(f).get("ban_until") or 0)
    except Exception:
        return 0


def _tavily_set_ban(reason):
    """写入 ban：now + 600s，自动创建目录。写失败不阻塞主流程。"""
    try:
        _TAVILY_BAN_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(_TAVILY_BAN_FILE, "w", encoding="utf-8") as f:
            json.dump({"ban_until": time.time() + _TAVILY_BAN_SECONDS,
                       "reason": str(reason)[:200],
                       "set_at": time.strftime("%Y-%m-%d %H:%M:%S")}, f,
                      ensure_ascii=False)
    except Exception:
        pass


def _tavily_err_kind(e):
    """把 Tavily 异常归类：'ban'（超时/连接失败/5xx）| 'auth'（4xx 鉴权参数错）| 'other'。
    依据 urllib 文档：HTTPError 带 .code；超时为 TimeoutError/socket.timeout；
    连接失败为 ConnectionError 或 URLError.reason 里的 OSError。"""
    if isinstance(e, urllib.error.HTTPError):
        return "ban" if e.code >= 500 else "auth"      # 5xx=服务错误 ban；4xx=key/参数问题不 ban
    if isinstance(e, (TimeoutError, ConnectionError)):
        return "ban"
    if isinstance(e, urllib.error.URLError):
        reason = getattr(e, "reason", None)
        if isinstance(reason, (TimeoutError, ConnectionError, OSError)):
            return "ban"
    return "other"   # 解析失败等：不 ban，照常降级兜底


_TIME_RANGE_SECS = {"day": 86400, "week": 604800, "month": 2592000, "year": 31536000}
# 各引擎时效筛选参数（请求阶段过滤，非结果排序）：
# - bing: qft=interval"秒数"（官方时间筛选 URL 参数）
# - baidu: gpc=stf=起,止|stftype=N（1天/2周/3月/4年，社区通用格式）
# - 360: 无稳定公开参数 → 静默跳过（契约：不支持时不报错、不筛）
_TIME_RANGE_ENGINE = {
    # 注意 URL 里的 % 是字面字符（URL 编码），用 f-string 拼，别用 % 格式化
    "bing": lambda tr: '&qft=interval%3D%22' + str(_TIME_RANGE_SECS[tr]) + '%22',
    "baidu": lambda tr: '&gpc=%s' % urllib.parse.quote(
        'stf=%d,%d|stftype=%d' % (
            int(time.time()) - _TIME_RANGE_SECS[tr], int(time.time()),
            {"day": 1, "week": 2, "month": 3, "year": 4}[tr])),
}


def web_search(query, max_results=5, key="", count=None, time_range=None):
    """联网搜索，降级链：Tavily（有Key）→ 内置多引擎爬虫。
    返回 JSON 数组字符串，每项含 title/url/snippet；全部失败返回 "[]"。
    count 为旧参数名，向后兼容；同关键词 10 分钟内复用缓存。
    time_range 可选时效筛选（day/week/month/year）：
    - Tavily 原生透传；爬虫侧 bing/baidu 拼原生时间参数、360 静默跳过；
    - 仅当显式传入时参与缓存 key（不传与旧缓存完全兼容）。
    （2026-12-03 移除 DuckDuckGo ddgs 一级：国内直连恒超时，白等 6s 才降级）"""
    n = max_results if count is None else count
    n = max(1, min(int(n or 5), 10))
    if not (query or "").strip():
        return "[]"
    q = query.strip()
    tr = time_range if time_range in _TIME_RANGE_SECS else None

    # ---- 查询缓存（10 分钟）：memcached/redis 的极简本地版，进程内字典即可 ----
    # time_range 只在显式传入时参与 key：同一关键词「无筛选」和「时效筛选」
    # 是不同结果集，混用会互相污染；不传时 key 与历史格式一致，兼容旧缓存。
    global _SEARCH_CACHE
    try:
        c_q, c_t, c_out = _SEARCH_CACHE
        if c_q == (q, n, tr) and time.time() - c_t < 600 and c_out:
            return c_out
    except NameError:
        pass

    # ---- 第一优先：Tavily API（用户自行填写 Key；timeout=8 retries=1 + 时间 ban）----
    if key:
        ban_left = _tavily_ban_until() - time.time()
        if ban_left > 0:
            # ban 冷却期内：直接跳过 Tavily 落内置爬虫兜底
            print(f"[web_search] Tavily 命中 ban 冷却（剩余 {int(ban_left)}s），跳过走 ddgs 兜底",
                  flush=True)
            trace_event("web_search", {"tavily": "ban_skipped",
                                       "ban_left_s": round(ban_left), "q": q[:60]})
        else:
            print("[web_search] Tavily 发起请求（timeout=8, retries=1）", flush=True)
            trace_event("web_search", {"tavily": "request",
                                       "timeout": 8, "retries": 1, "q": q[:60]})
            try:
                body = json.dumps(
                    dict({"api_key": key, "query": q, "max_results": n,
                          "include_answer": True},
                         **({"time_range": tr} if tr else {}))).encode()
                data = json.loads(_http("https://api.tavily.com/search", data=body,
                                        headers={"Content-Type": "application/json"},
                                        timeout=8, retries=1))
                items = [{"title": r.get("title", ""), "url": r.get("url", ""),
                          "snippet": str(r.get("content", ""))[:400]}
                         for r in data.get("results", [])[:n]]
                items = _format_search_items(items)
                if items:
                    out = json.dumps(items, ensure_ascii=False)
                    _SEARCH_CACHE = ((q, n, tr), time.time(), out)
                    print("[web_search] Tavily 成功", flush=True)
                    trace_event("web_search", {"tavily": "ok", "items": len(items),
                                               "q": q[:60]})
                    return out
                # 请求成功但 0 条结果：不算失败，正常降级内置爬虫
                print("[web_search] Tavily 返回 0 条，降级内置爬虫", flush=True)
                trace_event("web_search", {"tavily": "empty", "q": q[:60]})
            except Exception as e:
                kind = _tavily_err_kind(e)
                if kind == "auth":
                    # 401/400 鉴权/参数错误：绝不 ban，直接抛出让用户检查 key
                    print(f"[web_search] Tavily 鉴权/参数错误（{e}）：不 ban，直接抛出，"
                          f"请检查 searchKey 是否正确/有额度", flush=True)
                    trace_event("web_search", {"tavily": "auth_error",
                                               "err": str(e)[:120], "q": q[:60]})
                    raise
                if kind == "ban":
                    _tavily_set_ban(e)
                    print(f"[web_search] Tavily 超时/连接失败/5xx（{e}）→ 触发 ban "
                          f"{_TAVILY_BAN_SECONDS}s，降级兜底", flush=True)
                    trace_event("web_search", {"tavily": "banned",
                                               "err": str(e)[:120], "q": q[:60]})
                else:
                    # 解析失败等其他错误：不 ban，照常降级
                    print(f"[web_search] Tavily 其他错误（{e}），不 ban，降级兜底",
                          flush=True)
                    trace_event("web_search", {"tavily": "other_error",
                                               "err": str(e)[:120], "q": q[:60]})

    # ---- 第二优先（原 ddgs 一级已移除）：内置多引擎爬虫 ----
    # 移除依据（2026-12-03）：ddgs 国内直连恒超时（timeout=6 白等）后才降级，
    # 拖慢每次无 Key 搜索；多引擎爬虫（bing/360/百度）国内可达，直接兜底。
    try:
        items = _format_search_items(_multi_engine_search(q, n, time_range=tr))
        if items:
            out = json.dumps(items, ensure_ascii=False)
            _SEARCH_CACHE = ((q, n, tr), time.time(), out)
            return out
    except Exception:
        pass  # 爬虫失败 → 返回空数组
    return "[]"   # 说明书契约：全部检索链路失败 → 空数组


def _ip_loc():
    """出口 IP 定位公共实现（2026-11-30 实测修复）。

    背景：ip-api.com / ipapi.co 在国内网络基本不可达——trace 记录
    2026-11-30 17:17 get_location 耗时 70.3s；本机实测 ip-api.com
    8~22s 超时失败、ipapi.co 403。myip.ipip.net 实测 0.6s 可用，
    提为首选（纯文本，需解析），失败再回落国外接口。
    另加进程内缓存：出口 IP 短时间内不变，一次会话只查一次。"""
    if getattr(_ip_loc, "cache", None):
        return _ip_loc.cache
    city = region = country = isp = None
    # 1) myip.ipip.net（国内首选，实测 0.6s）：
    #    文本形如「当前 IP：x.x.x.x  来自于：中国 北京 北京  联通」
    try:
        txt = _http("https://myip.ipip.net", timeout=5)
        m = re.search(r"来自于：\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", txt)
        if m:
            country, region, city, isp = m.group(1), m.group(2), m.group(3), m.group(4)
    except Exception:
        pass
    # 2) ip-api.com（国外兜底，国内常超时，timeout 收窄防再卡 70s）
    if not city:
        try:
            d = json.loads(_http("http://ip-api.com/json/?lang=zh-CN", timeout=5))
            city, region, country, isp = d.get("city"), d.get("regionName"), d.get("country"), d.get("isp")
            if city:
                _ip_loc.geo = (d.get("lat"), d.get("lon"))
        except Exception:
            pass
    # 3) ipapi.co（第二兜底）
    if not city:
        try:
            d = json.loads(_http("https://ipapi.co/json/", timeout=5))
            city, region, country, isp = d.get("city"), d.get("region"), d.get("country_name"), d.get("org")
            if city:
                _ip_loc.geo = (d.get("latitude"), d.get("longitude"))
        except Exception:
            pass
    if not city:
        return None
    lat, lon = getattr(_ip_loc, "geo", (None, None))
    # ipip.net 不带经纬度：用城市名走 Open-Meteo 地理编码补齐
    if lat is None:
        try:
            g = _geocode(city)
            if g:
                lat, lon = g[1], g[2]
        except Exception:
            pass
    _ip_loc.cache = (city, region, country, lat, lon, isp)
    return _ip_loc.cache


def get_location():
    """按出口 IP 粗略定位（免 Key）。返回城市/省份/国家与经纬度。"""
    loc = _ip_loc()
    if not loc:
        return "IP 定位失败（网络不通或接口限流），可以让用户直接告诉你城市"
    city, region, country, lat, lon, isp = loc
    return ("IP 定位结果（精度到城市，VPN 会偏）：\n"
            "城市：%s\n省份：%s\n国家：%s\n经纬度：%s, %s\n网络：%s\n"
            "（如需精确位置，请在手机/浏览器里授权定位）"
            % (city, region or "-", country or "-", lat, lon, isp or "-"))


# Open-Meteo 地理编码只按原名（多为英文/本地名）匹配，中文译名搜不到甚至错配
# （实测「东京」会命中江苏的同名乡镇）。常见海外城市先翻译成英文名再查。
_WORLD_CITY_ZH_EN = {
    "纽约": "New York", "东京": "Tokyo", "伦敦": "London", "巴黎": "Paris",
    "首尔": "Seoul", "釜山": "Busan", "莫斯科": "Moscow", "柏林": "Berlin",
    "慕尼黑": "Munich", "罗马": "Rome", "米兰": "Milan", "马德里": "Madrid",
    "巴塞罗那": "Barcelona", "阿姆斯特丹": "Amsterdam", "维也纳": "Vienna",
    "苏黎世": "Zurich", "多伦多": "Toronto", "温哥华": "Vancouver",
    "洛杉矶": "Los Angeles", "旧金山": "San Francisco", "纽约州": "New York",
    "芝加哥": "Chicago", "西雅图": "Seattle", "波士顿": "Boston",
    "拉斯维加斯": "Las Vegas", "悉尼": "Sydney", "墨尔本": "Melbourne",
    "奥克兰": "Auckland", "新加坡": "Singapore", "曼谷": "Bangkok",
    "吉隆坡": "Kuala Lumpur", "曼彻斯特": "Manchester", "迪拜": "Dubai",
    "开罗": "Cairo", "东京都": "Tokyo", "首尔特别市": "Seoul",
}


def _geocode(city):
    """城市名 → 经纬度，Open-Meteo 地理编码（免 Key）。

    Open-Meteo geocoding 对复合地名（如「北京昌平」）搜不到、对海外城市中文名
    匹配不到，所以依次尝试：译名表 → 原名 → 去掉省/市前缀的剩余部分 → 分隔符拆段。
    """
    def _query(name):
        url = "https://geocoding-api.open-meteo.com/v1/search?count=1&language=zh&format=json&name=" + \
              urllib.parse.quote(name)
        # timeout=10 retries=1：与 get_weather 同因，避免地理编码卡 80s
        data = json.loads(_http(url, timeout=10, retries=1))
        results = data.get("results") or []
        if not results:
            return None
        r = results[0]
        return r.get("name"), r.get("latitude"), r.get("longitude"), r.get("country")

    # 先查译名表（整串命中优先，如「纽约」；也允许「美国纽约」这类带前缀的写法）
    en = _WORLD_CITY_ZH_EN.get(city)
    if not en:
        for zh, e in _WORLD_CITY_ZH_EN.items():
            if city.endswith(zh):
                en = e
                break
    if en:
        g = _query(en)
        if g:
            return g

    g = _query(city)
    if g:
        return g
    # 复合地名回退：先按常见分隔符拆段，再尝试去掉开头的行政区前缀（2~3 字）
    candidates = []
    for seg in re.split(r"[市省自治区\s·]+", city):
        seg = seg.strip()
        if seg and seg not in candidates:
            candidates.append(seg)
    for n in (2, 3):
        if len(city) > n and city[n:] and city[n:] not in candidates:
            candidates.append(city[n:])
    for cand in candidates:
        try:
            g = _query(cand)
        except Exception:
            g = None
        if g:
            return g
    return None


_WEATHER_CODES = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "小雨", 55: "中雨", 61: "小雨", 63: "中雨", 65: "大雨",
    71: "小雪", 73: "中雪", 75: "大雪", 80: "阵雨", 81: "强阵雨", 82: "暴雨",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴",
}


def get_weather(city="", days=3, lat=None, lon=None):
    """天气：Open-Meteo（免 Key，纯内置 HTTP 直调，不经过任何 MCP/浏览器/网页导航）。
    优先级：GPS 经纬度 > city 中文地名 geocoding > IP 定位。
    所有异常（超时/5xx/网络/地名找不到）一律返回友好文案，绝不抛出打断 graph 流程。
    _http 统一 timeout=10、retries=1（对齐 R4：单请求 ≤10s）。"""
    def _friendly(msg):
        return ("天气查询暂时失败：%s。请如实告诉用户现在拿不到天气数据，"
                "建议稍后再试或直接说明具体失败原因，绝对禁止编造任何温度/天气数字。" % msg)

    # ---- 入参规整 ----
    try:
        days = max(1, min(int(days or 3), 7))
    except (TypeError, ValueError):
        days = 3
    place, flat, flon = None, None, None
    try:
        if lat is not None and lon is not None and str(lat).strip() and str(lon).strip():
            flat, flon = float(lat), float(lon)
    except (TypeError, ValueError):
        flat = flon = None

    # ---- ① 定位：GPS > 地名 geocoding > IP ----
    if flat is not None and -90 <= flat <= 90 and -180 <= flon <= 180:
        place = "GPS 定位（%.4f, %.4f）" % (flat, flon)
        lat, lon = flat, flon
    elif str(city or "").strip():
        # R2 可观测埋点：上报地理编码段的 _http 实际参数（不改变任何业务逻辑）
        trace_event("get_weather", {"stage": "geocode",
                                    "timeout": 10, "retries": 1, "city": str(city)[:30]})
        try:
            g = _geocode(str(city).strip())
        except Exception as e:
            return _friendly("地理编码接口异常（%s）" % type(e).__name__)
        if not g:
            return ("没查到城市「%s」：地理编码没有命中这个地名，可能是写法太特殊。"
                    "请如实告知用户，并请他换个写法（如「昌平」「北京市昌平区」）；"
                    "绝对禁止自己编造温度或天气数据。" % city)
        place, lat, lon, country = g
        place = "%s（%s）" % (place, country or "")
    else:
        try:
            ip = _ip_loc()   # 2026-11-30 修复：改走 _ip_loc（ipip.net 首选 + 缓存）
            if not ip or ip[3] is None or ip[4] is None:
                return "没有提供城市名，IP 定位也没能拿到经纬度，请用户直接说一个城市名。"
            lat, lon = ip[3], ip[4]
            place = "%s（IP 定位）" % (ip[0] or "当前位置")
        except Exception:
            return "没有提供城市名，IP 定位也失败了，请用户直接说一个城市名。"

    # ---- ② forecast：当前实时 + 未来几天预报 ----
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
           "&current=temperature_2m,relative_humidity_2m,apparent_temperature,"
           "weather_code,wind_speed_10m,wind_direction_10m"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&timezone=auto&forecast_days=%d" % (lat, lon, days))
    # R2 可观测埋点：上报 forecast 段的 _http 实际参数（不改变任何业务逻辑）
    trace_event("get_weather", {"stage": "forecast",
                                "timeout": 10, "retries": 1, "place": str(place)[:30]})
    try:
        data = json.loads(_http(url, timeout=10, retries=1))
    except urllib.error.HTTPError as e:
        return _friendly("气象接口 HTTP %d（5xx=服务端故障）" % e.code if e.code >= 500
                         else "气象接口 HTTP %d" % e.code)
    except (TimeoutError, ConnectionError) as e:
        return _friendly("气象接口连接%s（%s）" % (
            "超时" if isinstance(e, TimeoutError) else "失败", type(e).__name__))
    except urllib.error.URLError as e:
        return _friendly("气象接口网络异常（%s）" % getattr(e, "reason", e))
    except Exception as e:
        return _friendly("接口返回解析失败（%s）" % type(e).__name__)

    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    if cur.get("temperature_2m") is None:
        return _friendly("气象接口返回了空数据")

    # ---- ③ 整理成通顺中文（风向 16 方位表）----
    def _wind_dir(deg):
        try:
            deg = float(deg)
        except (TypeError, ValueError):
            return ""
        names = ["北", "东北偏北", "东北", "东北偏东", "东", "东南偏东", "东南", "东南偏南",
                 "南", "西南偏南", "西南", "西南偏西", "西", "西北偏西", "西北", "西北偏北"]
        return names[int((deg % 360) / 22.5) % 16] + "风"

    wd = _wind_dir(cur.get("wind_direction_10m"))
    lines = ["%s当前天气：%s，气温 %.1f℃（体感 %.1f℃），相对湿度 %s%%，%s风速 %s km/h。" % (
        place,
        _WEATHER_CODES.get(cur.get("weather_code"), "未知"),
        float(cur.get("temperature_2m")), float(cur.get("apparent_temperature") or cur.get("temperature_2m")),
        cur.get("relative_humidity_2m"),
        ("%s " % wd) if wd else "",
        cur.get("wind_speed_10m"))]
    dates = daily.get("time") or []
    if dates:
        lines.append("未来%s天预报：" % len(dates[:days]))
    for i, d in enumerate(dates[:days]):
        lines.append("· %s：%s，最低 %s℃ ~ 最高 %s℃，降水概率 %s%%。" % (
            d,
            _WEATHER_CODES.get((daily.get("weather_code") or [None])[i], "未知"),
            (daily.get("temperature_2m_min") or [None])[i],
            (daily.get("temperature_2m_max") or [None])[i],
            (daily.get("precipitation_probability_max") or [None])[i]))
    return "\n".join(lines)


def get_time():
    """当前本地时间（LangChain datetime 工具同款用途，标准库实现）。"""
    import datetime as _dt
    now = _dt.datetime.now()
    week = "一二三四五六日"[now.weekday()]
    return ("现在时间：%s（周%s）\nISO：%s\nUnix 时间戳：%d"
            % (now.strftime("%Y-%m-%d %H:%M:%S"), week,
               now.isoformat(timespec="seconds"), int(now.timestamp())))


_CALC_ALLOWED_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
                        ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
                        ast.Pow, ast.USub, ast.UAdd)


class _CalcTooBig(Exception):
    pass


def _calc_safe_pow(base, exp):
    """幂运算防卡死：9**9**9 这类表达式静态检查拦不住，求值时按位数拦截。"""
    if abs(exp) > 10000:
        raise _CalcTooBig()
    if base != 0 and abs(base) > 1 and abs(exp) > 0:
        import math
        digits = abs(exp) * math.log10(abs(base))
        if digits > 100000:   # 结果超过 10 万位数字就拒绝
            raise _CalcTooBig()
    return base ** exp


def _calc_eval(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.BinOp):
        l, r = _calc_eval(node.left), _calc_eval(node.right)
        op = type(node.op)
        if op is ast.Pow:
            return _calc_safe_pow(l, r)
        if op is ast.Add:
            return l + r
        if op is ast.Sub:
            return l - r
        if op is ast.Mult:
            return l * r
        if op is ast.Div:
            return l / r
        if op is ast.FloorDiv:
            return l // r
        if op is ast.Mod:
            return l % r
        raise _CalcTooBig()
    if isinstance(node, ast.UnaryOp):
        v = _calc_eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else +v
    raise _CalcTooBig()


def calculator(expression):
    """安全计算器：AST 白名单求值，不 exec（LangChain Calculator 同用途，无依赖实现）。"""
    expr = str(expression or "").strip().replace("×", "*").replace("÷", "/").replace("^", "**")
    if not expr:
        return "表达式为空"
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        return "表达式不合法：%s（只支持 + - * / % ** ( ) 和数字）" % e
    for node in ast.walk(tree):
        if not isinstance(node, _CALC_ALLOWED_NODES):
            return "不支持的内容：%s（计算器只做纯数值运算，代码请用 run_python）" % type(node).__name__
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            return "只允许数字常量，不允许字符串"
    try:
        value = _calc_eval(tree.body)   # 自定义求值：幂运算带防卡死上限
        out = ("%s = %s" % (expr, repr(value)))
        if isinstance(value, float) and value == int(value) and abs(value) < 1e15:
            out += "（整数结果：%d）" % int(value)
        return out
    except ZeroDivisionError:
        return "除零错误"
    except OverflowError:
        return "数值溢出"
    except _CalcTooBig:
        return "结果/中间值过大（超过 10 万位数字），请分步计算"
    except Exception as e:
        return "计算失败：%s" % e


def run_python(code, work_dir=""):
    """执行一段 Python 代码并返回输出（smolagents PythonInterpreterTool 同用途）。"""
    if not str(code or "").strip():
        return "代码为空"
    low = re.sub(r"\s+", " ", str(code).lower())
    for bad in ("shutil.rmtree(", "os.system('format", 'os.system("format',
                "os.remove(:", "format-volume", "subprocess.run('shutdown",
                "send2trash(", "zwdelete", "reg delete"):
        if bad in low:
            return "被拒绝：代码命中高危黑名单（%s），破坏性操作不做。" % bad
    import tempfile
    try:
        f = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8")
        f.write(code)
        f.close()
        p = subprocess.run([sys.executable, f.name], capture_output=True, timeout=60)
        out = (p.stdout or b"").decode("utf-8", errors="replace")
        err = (p.stderr or b"").decode("utf-8", errors="replace")
        text = (out + (("\n[stderr]\n" + err) if err.strip() else "")).strip() or "（没有输出，可用 print 输出结果）"
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "\n…（已截断）"
        return "exit=%d\n%s" % (p.returncode, text)
    except subprocess.TimeoutExpired:
        return "代码超时（60 秒上限）"
    except Exception as e:
        return "执行失败：%s" % e
    finally:
        try:
            os.unlink(f.name)
        except Exception:
            pass


def wikipedia_search(query, lang="zh"):
    """维基百科搜索（smolagents WikipediaSearchTool 同用途；MediaWiki API 免 Key）。"""
    q = str(query or "").strip()
    if not q:
        return "搜索词为空"
    lang = lang if lang in ("zh", "en", "ja") else "zh"
    try:
        # 1) OpenSearch 找条目名
        data = json.loads(_http(
            "https://%s.wikipedia.org/w/api.php?action=opensearch&limit=5&format=json&search=%s"
            % (lang, urllib.parse.quote(q)),
            headers={"Accept": "application/json"}))
        titles = data[1] if isinstance(data, list) and len(data) > 1 else []
        if not titles:
            return "维基百科没找到「%s」相关条目" % q
        # 2) 逐条取摘要（REST summary 接口）
        out = []
        for i, title in enumerate(titles[:3], 1):
            try:
                s = json.loads(_http(
                    "https://%s.wikipedia.org/api/rest_v1/page/summary/%s"
                    % (lang, urllib.parse.quote(title.replace(" ", "_"))),
                    headers={"Accept": "application/json"}))
                extract = str(s.get("extract", ""))[:500]
                url = s.get("content_urls", {}).get("desktop", {}).get("page", "")
                out.append("%d. %s\n   %s\n   链接：%s" % (i, s.get("title", title), extract, url))
            except Exception:
                out.append("%d. %s（摘要获取失败）" % (i, title))
        return "\n\n".join(out)
    except Exception as e:
        return "维基百科查询失败：%s（可能是网络不通，被墙时用 web_search 代替）" % e


# 本地笔记（RAG-lite，mem0/LangChain Memory 同用途）：JSON 存储 + 关键词打分检索
# 路径延迟求值：frozen(exe) 模式下 server.py 会在运行时改写 APP_ROOT，
# import 时求值会把笔记写进解包临时目录，重启即丢
_NOTES_LOCK = threading.Lock()


def _notes_path():
    return os.path.join(APP_ROOT, "agent_data", "notes.json")


def _load_notes():
    try:
        with open(_notes_path(), "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except Exception:
        return []


def save_note(title, content):
    """保存一条长期记忆笔记，供后续对话用 search_notes 检索。"""
    title, content = str(title or "").strip() or "未命名", str(content or "").strip()
    if not content:
        return "内容为空，没保存"
    import datetime as _dt
    with _NOTES_LOCK:
        notes = _load_notes()
        notes.insert(0, {"title": title, "content": content,
                         "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
        os.makedirs(os.path.dirname(_notes_path()), exist_ok=True)
        with open(_notes_path(), "w", encoding="utf-8") as f:
            json.dump(notes[:500], f, ensure_ascii=False, indent=1)   # 上限 500 条
    return "已保存笔记「%s」（现共 %d 条）。之后用 search_notes 可以检索" % (title, min(len(notes), 500))


def search_notes(query):
    """按关键词检索自己的笔记（简单词重叠打分，无需向量库）。"""
    q = str(query or "").strip()
    if not q:
        return "检索词为空"
    notes = _load_notes()
    if not notes:
        return "还没有任何笔记，可先用 save_note 保存"
    terms = [t for t in re.split(r"[\s,，。;；|]+", q) if t]
    scored = []
    for n in notes:
        blob = (n.get("title", "") + " " + n.get("content", ""))
        score = sum(2 for t in terms if t in blob) + sum(1 for t in terms if t in n.get("title", ""))
        if score > 0:
            scored.append((score, n))
    if not scored:
        return "笔记里没搜到「%s」相关内容（共 %d 条笔记）" % (q, len(notes))
    scored.sort(key=lambda x: -x[0])
    out = ["搜到 %d 条相关笔记：" % len(scored)]
    for score, n in scored[:5]:
        out.append("「%s」（%s）：%s" % (n.get("title"), n.get("time"), str(n.get("content"))[:300]))
    return "\n".join(out)


# ----------------------------------------------------------------------
# 记忆按 user_id 隔离（第九阶段整改，XIAOFAN_MEMORY_USER_ISOLATE，默认 1）
# 【此处为适配层，上游无标准】目录布局 agent_data/memory/<uid>/memory.json
# 为本项目约定；user_id 清洗规则（仅 [A-Za-z0-9_-]{1,64}，非法一律回落
# "default"）用于防路径穿越。default 用户沿用存量 agent_data/memory.json
# 原文件——历史数据零迁移（向后兼容约束）。
# 开关=0 时无条件走原全局单文件路径（一键回滚）。
# ----------------------------------------------------------------------
_MEMORY_USER = threading.local()    # 每请求线程上下文（ThreadingHTTPServer 每请求一线程）


def set_memory_user(user_id):
    """设置当前请求线程的记忆用户（prepare 节点入口调用一次）。"""
    _MEMORY_USER.id = _sanitize_memory_user(user_id)


def _sanitize_memory_user(user_id):
    """user_id 文件名清洗：仅字母/数字/下划线/连字符，1-64 位；
    含 ../、/、\\ 等任何非法字符或超长 → 一律回落 default（安全约束）。"""
    uid = str(user_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", uid):
        return uid
    return "default"


def _memory_path(user_id=None):
    """记忆文件路径：user_id 显式参数优先，其次线程上下文，最后 default。
    - 隔离关闭（XIAOFAN_MEMORY_USER_ISOLATE=0）→ 原全局单文件（原行为）；
    - default → 存量 agent_data/memory.json（兼容历史会话）；
    - 其他合法 user_id → agent_data/memory/<uid>/memory.json。"""
    if os.environ.get("XIAOFAN_MEMORY_USER_ISOLATE", "1") != "1":
        return os.path.join(APP_ROOT, "agent_data", "memory.json")
    uid = _sanitize_memory_user(
        user_id if user_id is not None
        else getattr(_MEMORY_USER, "id", None))
    if uid == "default":
        return os.path.join(APP_ROOT, "agent_data", "memory.json")
    return os.path.join(APP_ROOT, "agent_data", "memory", uid, "memory.json")


_MEMORY_LOCK = threading.Lock()


def save_memory_facts(facts, user_id=None):
    """mem0 同用途：把自动抽取的用户事实合并进记忆库（去重，命中旧条目则刷新时间）。
    与 save_note（用户手动记）分开存，互不污染。
    user_id：可选，隔离模式下落到对应目录（None=线程上下文/default）。"""
    import datetime as _dt
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    added, updated = 0, 0
    mem_path = _memory_path(user_id)
    with _MEMORY_LOCK:
        try:
            with open(mem_path, "rb") as f:
                mem = json.loads(f.read().decode("utf-8"))
        except Exception:
            mem = []
        for raw in facts or []:
            fact = re.sub(r"\s+", " ", str(raw or "")).strip()[:120]
            if len(fact) < 4:
                continue
            hit = None
            for m in mem:
                a, b = fact.lower(), str(m.get("fact", "")).lower()
                # 去重：完全相同，或一方包含另一方（mem0 的 UPDATE/NOOP 判定的轻量版）
                if a == b or (len(a) >= len(b) and b in a) or (len(b) > len(a) and a in b):
                    hit = m
                    break
            if hit:
                hit["time"] = now
                updated += 1
            else:
                mem.insert(0, {"fact": fact, "time": now, "hits": 0})
                added += 1
        os.makedirs(os.path.dirname(mem_path), exist_ok=True)
        with open(mem_path, "w", encoding="utf-8") as f:
            json.dump(mem[:300], f, ensure_ascii=False, indent=1)   # 上限 300 条
    return "记忆库：新增 %d 条，刷新 %d 条（共 %d 条）" % (added, updated, min(len(mem), 300))


def retrieve_memory(query, top=3, user_id=None):
    """按当前提问检索相关记忆事实，返回字符串列表（供 server 注入 system）。
    user_id：可选，隔离模式下读对应目录（None=线程上下文/default）。"""
    q = str(query or "").strip()
    mem_path = _memory_path(user_id)
    try:
        with open(mem_path, "rb") as f:
            mem = json.loads(f.read().decode("utf-8"))
    except Exception:
        return []
    if not mem or not q:
        return []
    terms = [t for t in re.split(r"[\s,，。;；|？?]+", q) if len(t) >= 2]
    if not terms:
        return []

    def _bigrams(s):
        return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}

    q_bi = set()
    for t in terms:
        q_bi |= _bigrams(t)
    scored = []
    for m in mem:
        fact = str(m.get("fact", ""))
        score = sum(3 for t in terms if t in fact)          # 整词命中：高分
        if not score:
            bi = _bigrams(fact)
            ov = len(q_bi & bi)
            if ov and ov / len(q_bi) >= 0.2:               # bigram 重叠占比：中文模糊匹配
                score = ov * 0.5
        if score > 0:
            scored.append((score + m.get("hits", 0) * 0.1, m))
    scored.sort(key=lambda x: -x[0])
    picked = [m for _, m in scored[:max(1, min(int(top or 3), 5))]]
    with _MEMORY_LOCK:   # 命中计数（越常被用到的记忆权重越高，mem0 的 relevance 思路）
        for m in mem:
            if m in picked:
                m["hits"] = m.get("hits", 0) + 1
        try:
            with open(mem_path, "w", encoding="utf-8") as f:
                json.dump(mem, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    return [str(m.get("fact")) for m in picked]


def _is_private_host(host):
    """判断主机名是否指向内网/环回地址，防 SSRF（fetch_url 不允许打内网）。"""
    host = (host or "").strip().lower().strip("[]")
    if not host:
        return True
    if host in ("localhost",) or host.endswith(".localhost") or host.endswith(".local"):
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return True   # 解析失败的一律视为不可信
    for info in infos:
        ip = info[4][0]
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_reserved or addr.is_multicast):
            return True
    return False


def fetch_url(url):
    if not re.match(r"^https?://", url or ""):
        return "只支持 http/https 链接"
    try:
        host = urllib.parse.urlsplit(url).hostname
    except Exception:
        return "链接不合法"
    if _is_private_host(host):
        return "被拒绝：不允许访问内网/本机地址（安全限制）"
    try:
        raw = _http(url, timeout=15, retries=1)   # 2026-12-03 收敛：原默认 25s×3 重试最坏 75s，卡死搜索链路
    except urllib.error.HTTPError as e:
        # 反爬/失效页：把 HTTP 状态码翻译成模型能理解并如实转述的话术，不让裸异常往上抛
        reason = {403: "该网站拒绝脚本访问（403，通常是反爬限制）",
                  404: "页面不存在（404，链接可能已失效）",
                  410: "页面已被删除（410）",
                  429: "请求过于频繁（429，稍后再试）"}.get(e.code, "HTTP %d 错误" % e.code)
        return "（抓取失败：%s。请把真实情况告诉用户，可以换该站的其他页面或改用搜索摘要。）" % reason
    except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as e:
        # 网络/DNS/超时：同样转人话。e.reason 或 e 本身携带具体原因（超时/DNS解析失败等）
        reason = getattr(e, "reason", None) or e
        return "（抓取失败：无法连接到该网站——%s。可能是网络不通或站点已下线，请如实告诉用户。）" % reason
    text = ""
    # 首选 trafilatura：社区标准的正文抽取库，去导航/广告/页脚效果远好于正则
    try:
        import trafilatura
        text = trafilatura.extract(raw, url=url, include_comments=False,
                                   include_tables=True, favor_recall=True) or ""
    except Exception:
        text = ""
    if len(text.strip()) < 200:
        text = strip_html(raw)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n…（已截断）"
    return text or "（页面没有可读正文）"


def _roots(work_dir):
    roots = [os.path.abspath(APP_ROOT)]
    for p in str(work_dir or "").split(";"):
        p = p.strip()
        if p:
            roots.append(os.path.abspath(os.path.expanduser(p)))
    if len(roots) == 1:
        roots.append(os.path.abspath(os.path.expanduser("~")))
    return roots


def _check_path(path, work_dir):
    full = os.path.abspath(os.path.expanduser(path or "."))
    for root in _roots(work_dir):
        try:
            if os.path.commonpath([full, root]) == root:
                return full
        except ValueError:
            continue
    raise PermissionError("超出允许范围：%s（到设置里加「工作目录」）" % full)


def read_file(path, work_dir="", start=0, lines=400):
    full = _check_path(path, work_dir)
    if not os.path.isfile(full):
        return "文件不存在：%s" % full
    if os.path.getsize(full) > 8 * 1024 * 1024:
        return "文件太大（>8MB）"
    with open(full, "rb") as f:
        data = f.read()
    for enc in ("utf-8", "gbk"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return "看起来是二进制文件，读不了"
    rows = text.splitlines()
    start = max(0, int(start or 0))
    chunk = rows[start:start + max(1, int(lines or 400))]
    body = "\n".join(chunk)
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS] + "\n…（已截断）"
    return "%s（共 %d 行，本次 %d-%d）\n%s" % (
        full, len(rows), start + 1, start + len(chunk), body)


def list_dir(path=".", work_dir=""):
    full = _check_path(path, work_dir)
    if not os.path.isdir(full):
        return "目录不存在：%s" % full
    items = []
    for name in sorted(os.listdir(full))[:200]:
        p = os.path.join(full, name)
        try:
            items.append("[目录] " + name if os.path.isdir(p)
                         else "%s  %dKB" % (name, os.path.getsize(p) // 1024))
        except OSError:
            continue
    return full + "\n" + "\n".join(items)


# ---------- Cline 式 checkpoint：AI 改文件前自动快照，随时可回滚 ----------
# 参考 Cline 的 checkpoint 机制：每步写落地前存工作区快照，出问题一键回滚。
# 零依赖实现：原文件复制到 agent_data/checkpoints/ + index.jsonl 登记。

# ---------- OpenHands 式事件流 trace：每轮调用/工具执行都落 JSONL，可回放排查 ----------
# OpenHands 的 EventStream 思路：每一步（Action/Observation）都是一条事件，追加进流。

def trace_event(kind, data):
    """追加一条事件到 agent_data/traces/YYYY-MM-DD.jsonl。任何失败静默（trace 不能影响主流程）。"""
    try:
        import datetime as _dt
        d = os.path.join(APP_ROOT, "agent_data", "traces")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, time.strftime("%Y-%m-%d") + ".jsonl")
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind}
        rec.update(data or {})
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _checkpoint_dir():
    return os.path.join(APP_ROOT, "agent_data", "checkpoints")


def _snapshot_file(full):
    """改前快照：把原文件复制到 checkpoints/ 并登记 index.jsonl，返回备份名（失败返回空串，不阻塞写入）。"""
    try:
        cp = _checkpoint_dir()
        os.makedirs(cp, exist_ok=True)
        # 毫秒级时间戳 + 撞名递增：同一秒内多次改动也不能互相覆盖（踩过的坑）
        ms = int(time.time() * 1000) % 1000
        ts = "%s_%03d" % (time.strftime("%Y%m%d_%H%M%S"), ms)
        safe = re.sub(r"[^A-Za-z0-9._\-]", "_", os.path.basename(full))[-60:] or "file"
        bak = "%s_%s" % (ts, safe)
        n = 1
        while os.path.exists(os.path.join(cp, bak)):
            bak = "%s_%s_%d" % (ts, safe, n)
            n += 1
        with open(full, "rb") as src, open(os.path.join(cp, bak), "wb") as dst:
            dst.write(src.read())
        with open(os.path.join(cp, "index.jsonl"), "a", encoding="utf-8") as idx:
            idx.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                                  "file": os.path.abspath(full), "backup": bak},
                                 ensure_ascii=False) + "\n")
        return bak
    except Exception:
        return ""


def list_checkpoints(limit=15):
    """列出最近的文件改动记录（谁在什么时候改了哪个文件、备份名是什么）。"""
    idx = os.path.join(_checkpoint_dir(), "index.jsonl")
    if not os.path.isfile(idx):
        return "还没有 checkpoint 记录（AI 用 write_file/edit_file 改过已有文件后才有）"
    with open(idx, encoding="utf-8") as f:
        lines = [l for l in f.read().splitlines() if l.strip()]
    limit = max(1, min(int(limit or 15), 50))
    out = []
    for l in lines[-limit:]:
        try:
            d = json.loads(l)
            out.append("%s  改了 %s  （备份名：%s）" % (d.get("time", "?"), d.get("file", "?"), d.get("backup", "?")))
        except Exception:
            continue
    if not out:
        return "checkpoint 记录为空"
    return "最近的文件改动（时间倒序显示，最后一条是最早的）：\n" + "\n".join(reversed(out))


def restore_checkpoint(backup):
    """按备份名把文件回滚到改动前（Cline 的 restore 同用途）。"""
    name = os.path.basename(str(backup or "").strip())
    if not name:
        return "请给 backup 参数（先调 list_checkpoints 查看备份名）"
    cp = _checkpoint_dir()
    bak_full = os.path.join(cp, name)
    if not os.path.isfile(bak_full):
        return "找不到备份 %s（先 list_checkpoints 查看列表，注意备份名要完整）" % name
    target = None
    idx = os.path.join(cp, "index.jsonl")
    if os.path.isfile(idx):
        with open(idx, encoding="utf-8") as f:
            for l in f.read().splitlines():
                try:
                    d = json.loads(l)
                    if d.get("backup") == name:
                        target = d.get("file")
                except Exception:
                    continue
    if not target:
        return "备份存在但没有登记原始路径（记录损坏），无法自动回滚；可手动复制 %s" % bak_full
    # 回滚前也快照一次当前状态（回滚本身也可撤销，Cline 同款思路）
    _snapshot_file(target)
    with open(bak_full, "rb") as s, open(target, "wb") as t:
        t.write(s.read())
    return "已回滚 %s ← 备份 %s（回滚前的状态也已存了一份新快照，撤销回滚可再 restore）" % (target, name)


def write_file(path, content, work_dir=""):
    """新建或整体覆盖一个文本文件（参考 smolagents save_file：先校验边界再写）。"""
    full = _check_path(path, work_dir)
    content = str(content or "")
    existed = os.path.isfile(full)
    if existed and os.path.getsize(full) > 0:
        with open(full, "rb") as f:
            old = f.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
    else:
        old = ""
    os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
    bak = _snapshot_file(full) if existed else ""   # 覆盖已有文件前先快照（Cline checkpoint）
    with open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    if existed:
        return "已覆盖 %s（原 %d 字符 → 新 %d 字符）%s" % (
            full, len(old), len(content),
            ("；改前备份：%s（用户不满意可调 restore_checkpoint 回滚）" % bak) if bak else "")
    return "已创建 %s（%d 字符）" % (full, len(content))


def edit_file(path, old_string, new_string, work_dir="", replace_all=False):
    """局部替换（参考 dsh/claude code 的 edit：old 必须唯一命中，防写坏文件）。"""
    full = _check_path(path, work_dir)
    if not os.path.isfile(full):
        return "文件不存在：%s（先用 write_file 创建，或用 read_file 确认路径）" % full
    if os.path.getsize(full) > 8 * 1024 * 1024:
        return "文件太大（>8MB），请用 run_command 处理"
    with open(full, "rb") as f:
        data = f.read()
    text = None
    for enc in ("utf-8", "gbk"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return "看起来是二进制文件，编辑不了"
    old_string, new_string = str(old_string or ""), str(new_string or "")
    if not old_string:
        return "old_string 不能为空（覆盖整个文件请用 write_file）"
    n = text.count(old_string)
    if n == 0:
        return "old_string 在文件中没找到，先 read_file 核对原文（注意空格/换行）"
    if n > 1 and not replace_all:
        return "old_string 出现了 %d 次，为避免误改请扩大上下文使其唯一，或确认后用 replace_all=true" % n
    new_text = text.replace(old_string, new_string, n if (replace_all and n > 1) else 1)
    bak = _snapshot_file(full)   # 编辑前先快照（Cline checkpoint）
    with open(full, "w", encoding=enc, newline="") as f:
        f.write(new_text)
    return "已编辑 %s：%d 处替换（%d → %d 字符）%s" % (
        full, n if (replace_all and n > 1) else 1, len(text), len(new_text),
        ("；改前备份：%s（用户不满意可调 restore_checkpoint 回滚）" % bak) if bak else "")


def grep(pattern, path=".", work_dir="", max_results=30):
    """按正则搜文件内容（参考 ripgrep 语义，纯标准库实现）。"""
    import fnmatch as _fnm
    full = _check_path(path, work_dir)
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return "正则不合法：%s" % e
    max_results = max(1, min(int(max_results or 30), 100))
    hits, scanned = [], 0
    for dirpath, dirnames, filenames in os.walk(full):
        dirnames[:] = [d for d in dirnames if d not in (
            ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".idea", ".vscode")]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(p) > 2 * 1024 * 1024:
                    continue
            except OSError:
                continue
            scanned += 1
            try:
                with open(p, "rb") as f:
                    text = f.read().decode("utf-8", errors="ignore")
            except OSError:
                continue
            if "\x00" in text[:2000]:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append("%s:%d: %s" % (os.path.relpath(p, full), i, line.strip()[:200]))
                    if len(hits) >= max_results:
                        return "找到 %d+ 处（已截断，扫了 %d 个文件）：\n%s" % (max_results, scanned, "\n".join(hits))
    if not hits:
        return "没搜到匹配（扫了 %d 个文件）。试试放宽正则，或先用 list_dir 确认目录" % scanned
    return "找到 %d 处（扫了 %d 个文件）：\n%s" % (len(hits), scanned, "\n".join(hits))


def glob_files(pattern, path=".", work_dir=""):
    """按通配符找文件，如 **/*.py。限制在允许目录内。"""
    full = _check_path(path, work_dir)
    matches = []
    for dirpath, dirnames, filenames in os.walk(full):
        dirnames[:] = [d for d in dirnames if d not in (
            ".git", "node_modules", "__pycache__", ".venv", "venv")]
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), full).replace("\\", "/")
            if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(fn, pattern):
                matches.append(rel)
                if len(matches) >= 200:
                    break
        if len(matches) >= 200:
            break
    if not matches:
        return "没找到匹配 %s 的文件（在 %s 下）。注意 pattern 用相对路径，如 **/*.py" % (pattern, full)
    return "%s 下匹配 %s 的文件（%d 个，已截断则取前 200）：\n%s" % (
        full, pattern, len(matches), "\n".join(matches[:200]))


# 高危命令黑名单：即使 allowCommand 开着也拒绝（提示注入的最后防线）。
# 命中即拒，宁可误杀不可放行破坏性操作
_DANGEROUS_CMDS = (
    "format ", "format-volume", "diskpart", "cipher /w", "rd /s /q c:",
    "remove-item -recurse", "remove-itemitem -r", "rm -rf /", "rm -rf ~",
    "del /f /s /q c:\\", "rmdir /s /q c:\\", "shutdown", "restart-computer",
    "reg delete hk", "reg add hk", "bcdedit", "vssadmin delete",
    "wmic shadowshadow", "mklink", "attrib -s -h", "schtasks /create",
    "net user ", "net localgroup", "set-mppreference", "add-mppreference",
    "invoke-expression (invoke-webrequest", "iex (iwr", "iex(iwr",
    "curl | iex", "curl|bash", "wget | sh", "start-process -verb runas",
    "-encodedcommand", "downloadsstring", "netstat -ano", "taskkill /f /im",
)


def run_command(command, work_dir=""):
    low = " " + re.sub(r"\s+", " ", str(command or "").lower()) + " "
    for bad in _DANGEROUS_CMDS:
        if bad in low:
            return ("被拒绝：命令命中高危黑名单（%s…）。\n"
                    "这类破坏性/系统级操作一律不做；如是用户明确要求，请让用户自己在终端手动执行。" % bad.strip())
    cwd = None
    if work_dir:
        try:
            cwd = _check_path(work_dir, work_dir)
        except PermissionError:
            cwd = None
    shell = (["powershell", "-NoProfile", "-Command", command]
             if os.name == "nt" else ["bash", "-lc", command])
    try:
        p = subprocess.run(shell, capture_output=True, timeout=60, cwd=cwd)
        out = (p.stdout or b"").decode("utf-8", errors="replace")
        err = (p.stderr or b"").decode("utf-8", errors="replace")
        text = (out + (("\n[stderr]\n" + err) if err.strip() else "")).strip()
        text = text or "（命令没有输出）"
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "\n…（已截断）"
        return "exit=%d\n%s" % (p.returncode, text)
    except subprocess.TimeoutExpired:
        return "命令超时（60 秒）"


TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "联网搜索公开网页资料，支持时效筛选。参数：query（必填）：搜索词；max_results（可选，默认 5）：返回结果数量；time_range（可选，枚举 day/week/month/year）：时效过滤，无时效需求不传。内部链路：优先 Tavily（配置 key），无 key 或 Tavily 失败自动降级到内置多源爬虫；返回 [{title,url,snippet}]，全部失败返回 []。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索关键词（不要硬编码年份，时效交给 time_range）"},
            "max_results": {"type": "integer", "description": "期望返回结果数量，默认 5"},
            "time_range": {"type": "string", "enum": ["day", "week", "month", "year"],
                           "description": "可选时效筛选：day=一天内 week=一周内 month=一月内 year=一年内。仅当用户有最新/近期/热点/新闻等时效诉求时传入；无时效要求不要传"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "抓取指定网页的正文纯文本，用于精读搜索结果。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "读取本机文本文件（代码、配置、文档）。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "绝对路径"},
            "start": {"type": "integer", "description": "起始行，默认 0"},
            "lines": {"type": "integer", "description": "读取行数，默认 400"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "列出目录内容，找文件时先用它。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "新建或整体覆盖一个文本文件。修改已有文件请优先用 edit_file（更省更安全）。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "绝对路径"},
            "content": {"type": "string", "description": "完整文件内容"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "对已有文件做精确局部替换：old_string 必须与原文唯一匹配。改代码/文档首选这个。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "old_string": {"type": "string", "description": "要替换的原文（带足够上下文保证唯一）"},
            "new_string": {"type": "string", "description": "替换后的新文本"},
            "replace_all": {"type": "boolean", "description": "替换全部匹配，默认只替换唯一一处"}},
            "required": ["path", "old_string", "new_string"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": "在工作目录内按正则搜索文件内容，返回 文件:行号:内容。找代码/找配置先用它。",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "正则表达式"},
            "path": {"type": "string", "description": "起始目录，默认工作目录"},
            "max_results": {"type": "integer", "description": "最多返回条数，默认 30"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "glob_files",
        "description": "按通配符找文件路径，如 **/*.py、report*.docx。不知道确切文件名时先 glob 再 read。",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "通配符，如 **/*.py"},
            "path": {"type": "string", "description": "起始目录，默认工作目录"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": "在本机执行一条命令并返回输出（仅当用户开启了命令权限时可用）。",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "list_checkpoints",
        "description": "列出 AI 最近改过的文件记录（Cline checkpoint 同用途）。用户说'改坏了吗/刚才改了什么/想撤销'时先调它看备份名。",
        "parameters": {"type": "object", "properties": {
            "limit": {"type": "integer", "description": "最多返回条数，默认 15"}}}}},
    {"type": "function", "function": {
        "name": "restore_checkpoint",
        "description": "把文件回滚到改动前的备份版本（用户说'改坏了/撤销/恢复原来的'时用）。backup 参数来自 list_checkpoints 的备份名。",
        "parameters": {"type": "object", "properties": {
            "backup": {"type": "string", "description": "备份文件名，来自 list_checkpoints"}},
            "required": ["backup"]}}},
    {"type": "function", "function": {
        "name": "get_time",
        "description": "获取当前本地时间、星期、时间戳。用户问'现在几点/今天星期几'或需要时间基准时使用（无需联网）。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "calculator",
        "description": "精确计算数学表达式（+ - * / % ** 和括号）。任何数值计算都必须用它，不要心算，避免算错。",
        "parameters": {"type": "object", "properties": {
            "expression": {"type": "string", "description": "数学表达式，如 (1250*0.85+360)/3"}},
            "required": ["expression"]}}},
    {"type": "function", "function": {
        "name": "run_python",
        "description": "执行一段 Python 代码并返回 print 输出（60 秒上限）。适合复杂数据处理、批量计算、文件解析等计算器搞不定的事。仅当用户开启命令权限时可用。",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "完整 Python 代码，结果用 print() 输出"}},
            "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "wikipedia_search",
        "description": "查询维基百科百科知识（人物/概念/历史/术语等），返回摘要和链接。通用知识类问题优先用它，实时信息用 web_search。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "条目关键词"},
            "lang": {"type": "string", "description": "语言版本 zh/en/ja，默认 zh"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "save_note",
        "description": "把重要信息（用户偏好、结论、待办、事实）存成长期记忆笔记，跨对话可用。用户说'记住这个/记一下'时必须用它。",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "简短标题"},
            "content": {"type": "string", "description": "要记住的内容"}},
            "required": ["title", "content"]}}},
    {"type": "function", "function": {
        "name": "search_notes",
        "description": "检索之前保存的长期记忆笔记。用户问'我之前让你记的…/我的偏好是什么'或需要历史信息时先用它。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索关键词"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "get_location",
        "description": "按出口 IP 粗略判断用户所在城市（免 Key、无需授权，精度到城市）。用户问天气/本地信息但没说城市时可先调它。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "lark_cli",
        "description": "调用飞书/Lark 命令行（lark-cli，全量 OpenAPI）。可查日程/任务/消息记录/文档/多维表格/审批/OKR 等一切飞书功能。读操作直接执行；发消息、建文档等写操作需用户开启命令权限。args 为 lark-cli 子命令字符串，如 \"calendar +agenda\"、\"task +get-my-tasks\"、\"im +search 王小凡\"。",
        "parameters": {"type": "object", "properties": {
            "args": {"type": "string", "description": "lark-cli 子命令及参数（不含 lark-cli 本身）"}},
            "required": ["args"]}}},
    {"type": "function", "function": {
        "name": "get_weather",
        "description": "查询当前天气和未来几天预报（Open-Meteo，免 Key）。定位优先级：lat/lon（GPS，最准）> city > IP 自动定位。",
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string", "description": "城市名，如 上海/北京昌平；留空则按 IP 定位"},
            "lat": {"type": "number", "description": "纬度。若上下文提供了用户 GPS 定位，优先传 lat/lon，不要猜城市"},
            "lon": {"type": "number", "description": "经度。与 lat 搭配使用"},
            "days": {"type": "integer", "description": "预报天数 1-7，默认 3"}}}}},
]


def run_tool(call, perm=None):
    """执行一个 tool_call，返回字符串结果。"""
    perm = perm or {}
    fn = (call.get("function") or {})
    name = fn.get("name") or ""
    raw = fn.get("arguments") or "{}"
    try:
        args = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        # 不再静默置空：告诉模型参数格式错了，让它修正重试，避免浪费轮次
        return "参数不是合法 JSON（收到：%s）。请修正 arguments 格式后重试。" % str(raw)[:200]
    work_dir = perm.get("workDir") or ""
    # MCP 工具：名字以 mcp_ 开头的走 MCP 服务器执行（tools/call）
    if name.startswith("mcp_"):
        return mcp_call_tool(name, args)
    if name == "lark_cli":
        return lark_cli(args.get("args", ""), perm)
    try:
        if name == "web_search":
            return web_search(args.get("query", ""),
                              args.get("max_results", 5),
                              perm.get("searchKey") or "",
                              count=args.get("count"),
                              time_range=args.get("time_range"))
        if name == "fetch_url":
            return fetch_url(args.get("url", ""))
        if name == "read_file":
            return read_file(args.get("path", ""), work_dir,
                             args.get("start", 0), args.get("lines", 400))
        if name == "list_dir":
            return list_dir(args.get("path", "."), work_dir)
        if name == "write_file":
            return write_file(args.get("path", ""), args.get("content", ""), work_dir)
        if name == "edit_file":
            return edit_file(args.get("path", ""), args.get("old_string", ""),
                             args.get("new_string", ""), work_dir,
                             bool(args.get("replace_all")))
        if name == "grep":
            return grep(args.get("pattern", ""), args.get("path", "."), work_dir,
                        args.get("max_results", 30))
        if name == "glob_files":
            return glob_files(args.get("pattern", ""), args.get("path", "."), work_dir)
        if name == "run_command":
            if not perm.get("allowCommand"):
                return "被拒绝：用户没有开启命令执行权限，请让用户到设置里打开「允许执行命令」。"
            return run_command(args.get("command", ""), work_dir)
        if name == "list_checkpoints":
            return list_checkpoints(args.get("limit", 15))
        if name == "restore_checkpoint":
            return restore_checkpoint(args.get("backup", ""))
        if name == "get_time":
            return get_time()
        if name == "calculator":
            return calculator(args.get("expression", ""))
        if name == "run_python":
            if not perm.get("allowCommand"):
                return "被拒绝：用户没有开启命令执行权限，请让用户到设置里打开「允许执行命令」。"
            return run_python(args.get("code", ""), work_dir)
        if name == "wikipedia_search":
            return wikipedia_search(args.get("query", ""), args.get("lang", "zh"))
        if name == "save_note":
            return save_note(args.get("title", ""), args.get("content", ""))
        if name == "search_notes":
            return search_notes(args.get("query", ""))
        if name == "get_location":
            return get_location()
        if name == "get_weather":
            return get_weather(args.get("city", ""), args.get("days", 3),
                               lat=args.get("lat"), lon=args.get("lon"))
        return "未知工具：%s" % name
    except PermissionError as e:
        return "被拒绝：%s" % e
    except Exception as e:
        return "工具执行失败：%s" % e


def _which_lark():
    import shutil
    return shutil.which("lark-cli") or shutil.which("lark-cli.cmd")


# lark-cli 写操作动词：这些需要用户开"允许执行命令"权限（防止模型擅自发消息/改文档）
_LARK_WRITE_WORDS = ("send", "create", "delete", "update", "write", "reply", "add",
                     "remove", "patch", "set", "move", "mark", "upload", "import",
                     "approve", "reject", "subscribe", "unsubscribe")


def lark_cli(args, perm=None):
    """调用飞书命令行工具 lark-cli（全量 OpenAPI：消息/日历/任务/文档/表格/审批/OKR…）。
    读操作直接放行；写操作（发消息/建文档/改数据等）需要用户开「允许执行命令」。"""
    exe = _which_lark()
    if not exe:
        return "本机没有安装 lark-cli（npm install -g 后重启小凡）"
    a = str(args or "").strip()
    if not a:
        return "用法：lark_cli(args=\"<子命令> <参数>…\")，如 args=\"calendar +agenda\""
    low = " " + re.sub(r"\s+", " ", a.lower()) + " "
    # 安全白名单：凭据/登录态相关一律不给模型碰
    if re.search(r"\b(logout|token|credential|dpop|config\s+set)\b", low):
        return "被拒绝：登录态/凭据相关命令不开放给模型。"
    if not perm or not perm.get("allowCommand"):
        if any(w in low for w in _LARK_WRITE_WORDS):
            return ("被拒绝：这是飞书写操作（发消息/建文档/改数据），需要用户在设置里"
                    "打开「允许执行命令」权限；查询类操作不受限，可先做只读查询。")
    import shlex
    try:
        argv = [exe] + shlex.split(a)
    except ValueError as e:
        return "参数解析失败：%s" % e
    try:
        p = subprocess.run(argv, capture_output=True, timeout=90)
        out = (p.stdout or b"").decode("utf-8", errors="replace")
        err = (p.stderr or b"").decode("utf-8", errors="replace")
        text = (out + (("\n[stderr]\n" + err) if err.strip() else "")).strip()
        text = text or "（命令执行成功，无输出）"
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "\n…（已截断）"
        return "exit=%d\n%s" % (p.returncode, text)
    except subprocess.TimeoutExpired:
        return "lark-cli 超时（90 秒上限）"
    except Exception as e:
        return "执行失败：%s" % e


# ==================================================================
# 多媒体与知识库工具（参考 QwenLM/Qwen-Agent 的 image_gen / 视觉理解 /
# retrieval 三件套，零第三方依赖实现）
# ==================================================================

# server.py 每次对话请求进来时注入当前模型的 API 配置，供下面两个工具复用
_API_CTX = {"base": "", "key": "", "model": ""}


def set_api_ctx(base, key, model):
    _API_CTX.update({"base": (base or "").rstrip("/"), "key": key or "",
                     "model": model or ""})


_VISION_HINTS = ("glm-4v", "glm-4.5v", "glm-4.6v", "glm-5.3-flash", "glm-5.3-flashx",
                 "4o", "vision", "vl-", "claude", "gemini", "gpt-4-turbo",
                 "qwen-vl", "doubao-vision")


def _api_post(path, body, timeout=120):
    base, key = _API_CTX["base"], _API_CTX["key"]
    if not base:
        raise RuntimeError("模型 API 未配置（还没开始过对话）")
    req = urllib.request.Request(
        base + path, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def image_gen(prompt):
    """文生图：智谱 CogView（cogview-3-flash 免费）。图片存 agent_data/images/。"""
    prompt = (prompt or "").strip()
    if not prompt:
        return "画面描述为空"
    data = _api_post("/images/generations", {"model": "cogview-3-flash",
                                             "prompt": prompt})
    url = ((data.get("data") or [{}])[0].get("url") or "")
    if not url:
        return "生成失败：%s" % str(data)[:200]
    out_dir = os.path.join(APP_ROOT, "agent_data", "images")
    os.makedirs(out_dir, exist_ok=True)
    fname = "img_%s.png" % time.strftime("%Y%m%d_%H%M%S")
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=60) as r, \
            open(os.path.join(out_dir, fname), "wb") as f:
        f.write(r.read(10 * 1024 * 1024))
    url_path = "/api/file?f=images/" + fname
    # 磁盘容量保护：只保留最近 50 张生成图，更早的自动删除（产物目录治理）
    try:
        olds = sorted(
            (os.path.join(out_dir, n) for n in os.listdir(out_dir)
             if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))),
            key=os.path.getmtime)
        for old in olds[:-50]:
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception:
        pass
    return ("图片已生成保存：agent_data/images/%s（描述：%s）\n"
            "回复用户时，必须在答案里嵌入下面这行 Markdown，让图片直接显示在对话中：\n"
            "![生成的图片](%s)\n"
            "并告诉用户：图片已存到 agent_data/images/，点侧边栏「🗂 产物画布」可随时查看。"
            % (fname, prompt[:40], url_path))


def analyze_image(image, question=""):
    """看图：把本地路径或网络图片 URL 交给视觉模型分析（GLM-4V 免费）。
    参考 Qwen-Agent image_analysis：question 为空则做通用描述。"""
    image = (image or "").strip()
    if not image:
        return "缺少图片地址或本地路径"
    if re.match(r"^https?://", image):
        img_url = image
    else:
        p = image if os.path.isabs(image) else os.path.join(APP_ROOT, image)
        p = os.path.abspath(p)
        if not os.path.isfile(p):
            return "找不到本地图片：%s" % p
        import base64 as _b64
        ext = os.path.splitext(p)[1].lower().lstrip(".") or "png"
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        raw = open(p, "rb").read(8 * 1024 * 1024)
        img_url = "data:image/%s;base64,%s" % (mime, _b64.b64encode(raw).decode())
    model = _API_CTX["model"] or ""
    if not any(h in model.lower() for h in _VISION_HINTS):
        model = "glm-4v-flash"   # 主模型不带视觉时退到智谱免费视觉模型
    q = question.strip() or "请详细描述这张图片的内容。"
    data = _api_post("/chat/completions", {
        "model": model, "stream": False, "max_tokens": 1024,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": img_url}},
            {"type": "text", "text": q}]}]})
    try:
        return data["choices"][0]["message"]["content"] or "（模型没有返回内容）"
    except Exception:
        return "分析失败：%s" % str(data)[:200]


# ---------- 知识库（参考 Qwen-Agent retrieval：切块 + 相关性检索） ----------
# 文件放 agent_data/kb/（支持 txt/md），支持子文件夹。
# 索引按文件 mtime 缓存：文件一改下次查询自动重建对应块，永远不读旧版本。

_KB_CACHE = {}   # 文件路径 -> (mtime, [块])


def _kb_chunk(path, size=400):
    mtime = os.path.getmtime(path)
    hit = _KB_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        text = open(path, "rb").read().decode("utf-8", errors="replace")
    except Exception:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n|(?<=。)", text) if p.strip()]
    chunks, buf = [], ""
    for p in paras:
        if len(buf) + len(p) <= size:
            buf += ("" if not buf else "\n") + p
        else:
            if buf:
                chunks.append(buf)
            buf = p[:size]
    if buf:
        chunks.append(buf)
    _KB_CACHE[path] = (mtime, chunks)
    return chunks


def _kb_tokens(s):
    """中英混合简易分词：英文按词、中文按字（bigram 加权）。"""
    words = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", s.lower())
    out = list(words)
    zh = [w for w in words if re.match(r"[\u4e00-\u9fff]", w)]
    out += [a + b for a, b in zip(zh, zh[1:])]   # 中文 bigram 提升区分度
    return out


def kb_search(query, top_k=4):
    """在 agent_data/kb/ 知识库里按相关性检索文档片段（零依赖 TF 打分）。
    索引实时跟随文件变化：新增/修改/删除文档立即生效，无需重建。"""
    query = (query or "").strip()
    if not query:
        return "检索词为空"
    kb_dir = os.path.join(APP_ROOT, "agent_data", "kb")
    if not os.path.isdir(kb_dir):
        return ("知识库为空。把 .txt / .md 文档放进 agent_data/kb/ 文件夹"
                "（可建子文件夹）即可自动收录。")
    q_tokens = _kb_tokens(query)
    q_set = set(q_tokens)
    scored = []
    for root, _dirs, files in os.walk(kb_dir):
        for fn in files:
            if not fn.lower().endswith((".txt", ".md")):
                continue
            path = os.path.join(root, fn)
            for i, chunk in enumerate(_kb_chunk(path)):
                c_set = set(_kb_tokens(chunk))
                if not c_set:
                    continue
                inter = q_set & c_set
                if not inter:
                    continue
                score = len(inter) / (len(q_set) ** 0.5 * len(c_set) ** 0.25)
                scored.append((score, fn, i, chunk))
    if not scored:
        return "知识库里没有找到与「%s」相关的内容" % query
    scored.sort(reverse=True)
    out = []
    for score, fn, i, chunk in scored[:max(1, min(int(top_k or 4), 8))]:
        out.append("[%s 片段%d 相关度%.2f]\n%s" % (fn, i + 1, score,
                                                 chunk[:MAX_CHARS // 4]))
    return "\n\n".join(out)


# ==================================================================
# MCP（Model Context Protocol）客户端 —— 零依赖实现
# 协议：Anthropic 开源的 stdio JSON-RPC（MIT）。配置 agent_data/mcp_servers.json
# 后，启动时拉起各 MCP 服务器，把它们的工具自动挂进 TOOL_DEFS（前缀 mcp_），
# 小凡即插即用整个 MCP 生态的现成工具，无需逐个手写。
# ==================================================================

_MCP_PROCS = {}        # server名 -> Popen
_MCP_TOOLS = {}        # server名 -> [ {name, description, inputSchema} ]
_MCP_STATUS = {}       # server名 -> starting / ready / failed:原因
_MCP_LOCK = threading.Lock()
_MCP_NEXT_ID = [1]


def _mcp_config_path():
    return os.path.join(APP_ROOT, "agent_data", "mcp_servers.json")


def _mcp_rpc(proc, method, params, timeout=30):
    """给 MCP 服务器发一条 JSON-RPC 请求，按 id 等回对应响应（行分隔 JSON）。
    每个 MCP 服务器一把锁：不同服务器可并发调用，互不阻塞。"""
    locks = _MCP_PROCS.setdefault("#locks", {})
    lock = locks.setdefault(id(proc), threading.Lock())
    with lock:
        rid = _MCP_NEXT_ID[0]
        _MCP_NEXT_ID[0] += 1
        req = (json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                           "params": params}) + "\n").encode("utf-8")
        proc.stdin.write(req)
        proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                raise ConnectionError("MCP 服务器关闭了连接")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError("MCP 错误: %s" % msg["error"])
                return msg.get("result") or {}
        raise TimeoutError("MCP 响应超时（%ss）" % timeout)


def mcp_reset():
    """停掉所有 MCP 服务器进程并清空状态（设置里保存配置后重新挂载用）。"""
    for p in _MCP_PROCS.values():
        try:
            p.kill()
        except Exception:
            pass
    _MCP_PROCS.clear()
    _MCP_TOOLS.clear()
    _MCP_STATUS.clear()


def mcp_status():
    """返回当前挂载概览（服务器名 → 工具名列表）。"""
    return {s: [t["name"] for t in tools] for s, tools in _MCP_TOOLS.items()}


def mcp_lifecycle():
    """返回每个服务器的生命周期状态（starting/ready/failed），前端展示首次下载进度用。"""
    return dict(_MCP_STATUS)


def mcp_init():
    """读配置、拉起所有 MCP 服务器、握手并拉取工具清单。失败的服务器跳过不拖垮主程序。"""
    cfg_path = _mcp_config_path()
    try:
        cfg = json.loads(open(cfg_path, "rb").read().decode("utf-8"))
    except Exception:
        return
    for srv in cfg.get("servers") or []:
        sname = str(srv.get("name") or "").strip()
        cmd = srv.get("command") or ""
        if not sname or not cmd or sname in _MCP_PROCS:
            continue
        _MCP_STATUS[sname] = "starting"   # 首次运行 npx/uvx 会下载包，可能要等几十秒
        try:
            # Windows 上 npx/uvx 实际是 npx.cmd/uvx.cmd，Popen 直呼 "npx" 会 WinError 2；
            # shutil.which 自动解析出带扩展名的真实路径（找不到时保持原值，交给后面的报错兜底）
            import shutil as _shutil
            resolved = _shutil.which(cmd) or cmd
            proc = subprocess.Popen(
                [resolved] + list(srv.get("args") or []),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=srv.get("cwd") or None,
                env={**os.environ, **(srv.get("env") or {})})
            _MCP_PROCS[sname] = proc
            _mcp_rpc(proc, "initialize", {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "xiaofan", "version": "1.9"}}, timeout=120)
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            proc.stdin.flush()
            res = _mcp_rpc(proc, "tools/list", {}, timeout=60)
            tools = []
            for t in (res.get("tools") or []):
                tname = "%s" % t.get("name", "")
                tools.append({
                    "name": "mcp_%s_%s" % (sname, tname),
                    "description": "[MCP:%s] %s" % (sname, t.get("description", "")),
                    "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}}})
            _MCP_TOOLS[sname] = tools
            _MCP_STATUS[sname] = "ready"
            print("[MCP] %s 已连接，挂载 %d 个工具" % (sname, len(tools)), flush=True)
        except Exception as e:
            _MCP_STATUS[sname] = "failed:%s" % str(e)[:120]
            print("[MCP] %s 启动失败，已跳过：%s" % (sname, e), flush=True)
            try:
                _MCP_PROCS.pop(sname, None).kill()
            except Exception:
                pass


def mcp_tool_defs():
    """把所有 MCP 服务器工具转成 OpenAI function calling 格式，追加到工具清单。"""
    out = []
    for tools in _MCP_TOOLS.values():
        for t in tools:
            out.append({"type": "function", "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["inputSchema"]}})
    return out


def mcp_call_tool(fullname, args):
    """执行 mcp_<server>_<tool> 形式的调用。"""
    rest = fullname[len("mcp_"):]
    for sname in _MCP_TOOLS:
        if rest.startswith(sname + "_"):
            tool = rest[len(sname) + 1:]
            proc = _MCP_PROCS.get(sname)
            if not proc or proc.poll() is not None:
                return "MCP 服务器 %s 已断开" % sname
            try:
                res = _mcp_rpc(proc, "tools/call",
                               {"name": tool, "arguments": args}, timeout=120)
                parts = []
                for c in (res.get("content") or []):
                    if c.get("type") == "text":
                        parts.append(c.get("text", ""))
                    else:
                        parts.append(json.dumps(c, ensure_ascii=False))
                if res.get("isError"):
                    return "工具返回错误：" + ("\n".join(parts) or "未知错误")
                return ("\n".join(parts) or "（无输出）")[:MAX_CHARS]
            except Exception as e:
                return "MCP 调用失败：%s" % e
    return "未知 MCP 工具：%s" % fullname
