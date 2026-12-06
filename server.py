#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tin Nhanh Chính Thống - máy chủ tổng hợp tin tức thời gian thực.

* Chỉ lấy tin từ DANH SÁCH TRẮNG trong sources.json (báo chí được cấp phép
  tại Việt Nam và cơ quan báo chí / hãng tin quốc tế lớn).
* Mỗi bài đi qua nhiều lớp kiểm tra: đúng tên miền tòa soạn, đủ tiêu đề và
  liên kết hợp lệ, thời gian đăng hợp lý, nội dung được làm sạch HTML.
* Gom nhóm các bài nói về cùng một sự kiện để XÁC THỰC CHÉO: tin được từ 2
  nguồn độc lập trở lên cùng đưa mới được xếp vào "Tin nóng".
* Quét nguồn liên tục (45-90 giây/lần, dùng ETag/Last-Modified + gzip) và đẩy
  tin mới tới trình duyệt ngay lập tức qua Server-Sent Events.

Chạy:   python server.py                (mở http://127.0.0.1:8686)
        python server.py --port 9000 --host 0.0.0.0 --no-browser
Chỉ dùng thư viện chuẩn của Python 3.8+, không cần cài thêm gì.
"""

import argparse
import gzip
import hashlib
import html
import html.entities
import json
import math
import os
import queue
import random
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zlib
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

APP_NAME = "Tin Nhanh Chính Thống"
VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_FILE = os.path.join(DATA_DIR, "cache.json")
SOURCES_FILE = os.path.join(BASE_DIR, "sources.json")

VN_TZ = timezone(timedelta(hours=7))
HOUR_MS = 3_600_000
RETENTION_HOURS = 72          # giữ tin trong 72 giờ
MAX_ARTICLES = 6000
MAX_ITEMS_PER_FEED = 100
SNAPSHOT_LIMIT = 3000
FETCH_TIMEOUT = 15
MAX_FEED_BYTES = 8 * 1024 * 1024
WORKERS = 8
CLUSTER_WINDOW_MS = 36 * HOUR_MS
CLUSTER_THRESHOLD = 0.5       # độ giống tiêu đề tối thiểu để coi là cùng sự kiện
HOT_WINDOW_MS = 24 * HOUR_MS
BREAKING_MIN_SOURCES = 3
BREAKING_WINDOW_MS = 4 * HOUR_MS
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 TinNhanhChinhThong/1.0")
DEFAULT_INTERVALS = {"latest": 45, "domestic": 90, "world": 75}

STOP = threading.Event()


def now_ms():
    return int(time.time() * 1000)


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


# ============================================================ xử lý văn bản
TAG_RE = re.compile(r"<[^>]*>")
WS_RE = re.compile(r"\s+")
IMG_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.I)
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f​-‏  ﻿]")
WORD_RE = re.compile(r"\w+")


def unescape_deep(s):
    """Giải mã thực thể HTML, kể cả khi bị mã hóa hai lần (&amp;aacute;)."""
    for _ in range(3):
        t = html.unescape(s)
        if t == s:
            break
        s = t
    return s


def clean_text(s, limit=None):
    """Bỏ toàn bộ thẻ HTML, chỉ giữ văn bản thuần."""
    if not s:
        return ""
    s = unescape_deep(s)
    s = TAG_RE.sub(" ", s)
    s = unescape_deep(s)
    s = CTRL_RE.sub("", s)
    s = unicodedata.normalize("NFC", WS_RE.sub(" ", s).strip())
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",;:-–") + "…"
    return s


def safe_url(u):
    u = unescape_deep((u or "").strip())
    if u.startswith("//"):
        u = "https:" + u
    try:
        p = urlparse(u)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.netloc or any(c in u for c in ' "<>\\'):
        return None
    return u


TRACKING_PARAM = re.compile(r"^(utm_|fbclid|gclid|cmpid|at_|ito$|CMP$|rss$|ref$|src$)", re.I)


def canonical_url(u):
    p = urlparse(u)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAM.match(k)]
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path, p.params, urlencode(q), ""))


def article_id(u):
    p = urlparse(u)
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    key = host + p.path.rstrip("/") + ("?" + p.query if p.query else "")
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def host_allowed(u, domains):
    h = (urlparse(u).hostname or "").lower()
    return any(h == d or h.endswith("." + d) for d in domains)


def norm_title(t):
    return " ".join(WORD_RE.findall(unicodedata.normalize("NFC", t).lower()))


# ============================================================ thời gian
MDY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?$")
SHORT_TZ_RE = re.compile(r"([+-])(\d{2})$")


def parse_date(s, default_tz):
    """Đọc thời gian đăng bài (RFC 822, ISO 8601, hoặc M/D/YYYY h:mm:ss AM/PM)."""
    s = (s or "").strip()
    if not s:
        return None
    dt = None
    try:
        dt = parsedate_to_datetime(SHORT_TZ_RE.sub(r"\g<1>\g<2>00", s))
    except Exception:
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            dt = None
    if dt is None:
        m = MDY_RE.match(s)
        if m:
            mo, d, y, hh, mi, ss, ap = m.groups()
            hh = int(hh)
            if ap:
                ap = ap.lower()
                if ap == "pm" and hh < 12:
                    hh += 12
                elif ap == "am" and hh == 12:
                    hh = 0
            try:
                dt = datetime(int(y), int(mo), int(d), hh, int(mi), int(ss or 0))
            except ValueError:
                dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    try:
        return int(dt.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return None


# ============================================================ đọc RSS / Atom
XML_BUILTIN = {"amp", "lt", "gt", "quot", "apos"}
ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*|#[0-9]+|#x[0-9A-Fa-f]+);")
BARE_AMP_RE = re.compile(r"&(?!(?:[A-Za-z][A-Za-z0-9]*|#[0-9]+|#x[0-9A-Fa-f]+);)")
XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)
ENC_RE = re.compile(rb"""<\?xml[^>]*encoding=["']([A-Za-z0-9._-]+)["']""", re.I)


def _entity(m):
    name = m.group(1)
    if name in XML_BUILTIN or name.startswith("#"):
        return m.group(0)
    cp = html.entities.name2codepoint.get(name)
    return "&#%d;" % cp if cp else "&amp;" + name + ";"


def parse_xml(body):
    head = body[:512].lstrip().lower()
    if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
        raise ValueError("Nguồn trả về trang HTML, không phải RSS")
    try:
        return ET.fromstring(body.lstrip())
    except ET.ParseError:
        pass
    # Sửa các lỗi XML thường gặp của báo điện tử rồi thử lại.
    m = ENC_RE.search(body[:300])
    enc = m.group(1).decode("ascii") if m else "utf-8"
    try:
        text = body.decode(enc, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    text = XML_DECL_RE.sub("", text.lstrip("﻿ \r\n\t"))
    text = CTRL_RE.sub("", text)
    text = ENTITY_RE.sub(_entity, text)
    text = BARE_AMP_RE.sub("&amp;", text)
    return ET.fromstring(text.encode("utf-8"))


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _is_image(url, mime):
    return (mime or "").startswith("image") or bool(re.search(r"\.(jpe?g|png|webp|gif|avif)(\?|$)", url or "", re.I))


def parse_feed(body, default_tz):
    root = parse_xml(body)
    nodes = []
    for el in root.iter():
        if _local(el.tag) in ("item", "entry"):
            nodes.append(el)
            if len(nodes) >= MAX_ITEMS_PER_FEED:
                break
    items = []
    for it in nodes:
        title = link = guid = date = date2 = desc = content = image = ""
        cats = []
        for c in it:
            n = _local(c.tag)
            txt = c.text or ""
            if n == "title" and not title:
                title = "".join(c.itertext())
            elif n == "link":
                href = c.get("href")
                if href:
                    rel = c.get("rel", "alternate")
                    if rel == "alternate" and not link:
                        link = href
                    elif rel == "enclosure" and not image and _is_image(href, c.get("type")):
                        image = href
                elif txt.strip() and not link:
                    link = txt.strip()
            elif n == "guid":
                guid = txt.strip()
            elif n in ("pubDate", "published", "issued"):
                date = date or txt.strip()
            elif n in ("updated", "date", "modified"):
                date2 = date2 or txt.strip()
            elif n in ("description", "summary") and not desc:
                desc = "".join(c.itertext())
            elif n == "encoded" or (n == "content" and not c.get("url")):
                content = content or "".join(c.itertext())
            elif n in ("content", "thumbnail") and c.get("url"):
                if not image and (n == "thumbnail" or c.get("medium") == "image" or _is_image(c.get("url"), c.get("type"))):
                    image = c.get("url")
            elif n == "group":
                for g in c:
                    if _local(g.tag) in ("content", "thumbnail") and g.get("url") and not image:
                        if _is_image(g.get("url"), g.get("type")) or _local(g.tag) == "thumbnail" or g.get("medium") == "image":
                            image = g.get("url")
            elif n == "enclosure" and c.get("url") and not image and _is_image(c.get("url"), c.get("type")):
                image = c.get("url")
            elif n == "image" and not image:
                image = txt.strip() or next((x.text for x in c if _local(x.tag) == "url" and x.text), "") or ""
            elif n == "category":
                cat = (txt or c.get("term") or "").strip()
                if cat:
                    cats.append(cat)
        if not link and guid.startswith("http"):
            link = guid
        if not image:
            m = IMG_RE.search(unescape_deep(desc or "")) or IMG_RE.search(unescape_deep(content or ""))
            if m:
                image = m.group(1)
        clean_title = clean_text(title, 300)
        summary = clean_text(desc or content, 320)
        if summary and norm_title(summary) == norm_title(clean_title):
            summary = ""
        items.append({
            "title": clean_title,
            "link": safe_url(link),
            "image": safe_url(image) if image else None,
            "summary": summary,
            "ts": parse_date(date or date2, default_tz),
            "cats": [clean_text(x, 60).lower() for x in cats[:6]],
        })
    return items


# ============================================================ phân loại trong nước / quốc tế
DOMESTIC_PHRASES = """việt nam|vn|vietnam|hà nội|tp.hcm|tphcm|tp hcm|thành phố hồ chí minh|sài gòn|đà nẵng|hải phòng|cần thơ|huế|
lai châu|điện biên|sơn la|lạng sơn|quảng ninh|thanh hóa|thanh hoá|nghệ an|hà tĩnh|cao bằng|tuyên quang|lào cai|thái nguyên|
phú thọ|bắc ninh|hưng yên|ninh bình|quảng trị|quảng ngãi|gia lai|khánh hòa|khánh hoà|lâm đồng|đắk lắk|đồng nai|tây ninh|
vĩnh long|đồng tháp|cà mau|an giang|bình dương|bà rịa|vũng tàu|long an|tiền giang|bến tre|kiên giang|phú quốc|nha trang|
đà lạt|hạ long|sa pa|bắc giang|hải dương|thái bình|nam định|hà nam|vĩnh phúc|yên bái|hòa bình|hoà bình|quảng nam|quảng bình|
bình định|phú yên|kon tum|đắk nông|bình phước|bình thuận|ninh thuận|trà vinh|sóc trăng|bạc liêu|hậu giang|biên hòa|
thủ đức|côn đảo|trường sa|hoàng sa|tây nguyên|miền tây|đồng bằng sông cửu long|bộ chính trị|ban bí thư|tổng bí thư|
chủ tịch nước|mặt trận tổ quốc|ubnd|hđnd|công an tỉnh|công an thành phố|bộ công an|bộ quốc phòng|bộ y tế|bộ giáo dục|
bộ tài chính|bộ xây dựng|bộ công thương|bộ nội vụ|bộ ngoại giao|thủ tướng chính phủ|phó thủ tướng|đại biểu quốc hội|
thủ tướng phạm minh chính|chủ tịch quốc hội|người việt"""
FOREIGN_PHRASES = """trung quốc|nhật bản|hàn quốc|triều tiên|ấn độ|thái lan|campuchia|indonesia|malaysia|singapore|philippines|
myanmar|đài loan|hong kong|hồng kông|ukraine|israel|iran|iraq|syria|gaza|hamas|hezbollah|houthi|lebanon|li băng|yemen|ả rập|
saudi|qatar|uae|thổ nhĩ kỳ|ai cập|nam phi|châu phi|châu âu|liên minh châu âu|eu|nato|liên hợp quốc|lhq|nhà trắng|
điện kremlin|kremlin|lầu năm góc|washington|moscow|matxcơva|bắc kinh|tokyo|seoul|bình nhưỡng|paris|london|berlin|
brussels|canada|mexico|brazil|argentina|venezuela|cuba|colombia|chile|peru|australia|new zealand|vương quốc anh|nước anh|
thủ tướng anh|hoàng gia anh|ba lan|hungary|romania|sudan|ethiopia|nigeria|kenya|hà lan|thụy sĩ|thụy điển|na uy|
phần lan|đan mạch|hy lạp|bồ đào nha|tây ban nha|italy|ireland|scotland|pakistan|afghanistan|bangladesh|sri lanka|nepal|
mông cổ|kazakhstan|belarus|serbia|trump|putin|tập cận bình|zelensky|netanyahu|biden|tổng thống|nhà vua|quốc vương|
hoàng gia|đảng cộng hòa|đảng dân chủ|phố wall|wall street|nasa|spacex|elon musk|opec|imf|eo biển hormuz|biển đỏ"""
# Tên nước một âm tiết: chỉ tính khi viết hoa và đứng riêng (không nằm trong tên riêng như "Tân Mỹ", "Lào Cai").
FOREIGN_SINGLE = {"mỹ", "nga", "pháp", "đức", "ý", "úc", "lào", "nhật", "hàn", "anh", "trung", "ấn"}
FOREIGN_SINGLE_REQUIRED = {"mỹ", "nga", "pháp", "đức", "ý", "úc", "lào", "nhật"}  # "anh/trung/hàn/ấn" quá mơ hồ
SINGLE_NEXT_EXCLUDE = {"phẩm", "thuật", "nghệ", "viện", "luật", "lý", "chế", "nhân", "quyền", "lệnh", "điển", "ký",
                       "thực", "tụng", "kiến", "nghĩa", "tưởng", "thức", "định", "chí", "muốn", "tế", "trình", "lệ"}
SINGLE_PREV_EXCLUDE = {"chị", "cô", "bà", "em", "anh", "ông", "bé", "cháu", "mẹ", "vợ", "con", "thí", "sinh", "nữ", "tên"}


def _phrase_set(text):
    return {p.strip() for p in text.replace("\n", "").split("|") if p.strip()}


DOMESTIC_SET = _phrase_set(DOMESTIC_PHRASES)
FOREIGN_SET = _phrase_set(FOREIGN_PHRASES)


def _has_phrase(padded, phrases):
    return any((" " + p + " ") in padded for p in phrases)


def classify_vi(title, cats):
    for c in cats:
        if "thế giới" in c or "quốc tế" in c:
            return "intl"
        if "thời sự" in c or "trong nước" in c or "xã hội" in c:
            return "vn"
    t = unicodedata.normalize("NFC", title)
    padded = " " + re.sub(r"[^\w.]+|\.(?=\s|$)", " ", t.lower()) + " "
    if _has_phrase(padded, DOMESTIC_SET):
        return "vn"
    if _has_phrase(padded, FOREIGN_SET):
        return "intl"
    toks = WORD_RE.findall(t)
    for i, tok in enumerate(toks):
        low = tok.lower()
        if low not in FOREIGN_SINGLE_REQUIRED or not tok[0].isupper():
            continue
        prev = toks[i - 1] if i > 0 else None
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if prev and (prev[0].isupper() or prev.lower() in SINGLE_PREV_EXCLUDE):
            continue
        if nxt and (nxt[0].isupper() or nxt.lower() in SINGLE_NEXT_EXCLUDE):
            continue
        return "intl"
    return "vn"


# ============================================================ gom nhóm sự kiện (xác thực chéo)
VI_STOP = set("""và của có là được cho với các những một trong khi đã sẽ không này đến từ tại về ra theo vào lên bị
sau trước như để thì mà cũng nhiều gì nào đang vẫn hơn rất lại nên nếu do vì đây đó ở qua sự còn chỉ hay hoặc trên
dưới giữa tới làm thế sao ai hôm nay ngày mới ông bà anh chị""".split())
EN_STOP = set("""a an the of to in on for and or but with at by from as is are was were be been being has have had do
does did will would could should may might can it its this that these those he she they we you i his her their our
your who whom whose what which when where why how not no than then there here up down out off over under after before
about into amid among against between through during new news live update updates says say said report reports video
watch latest more most just also very via vs us""".split())


def title_features(title, lang):
    toks = WORD_RE.findall(unicodedata.normalize("NFC", title).lower())
    out = []
    for t in toks:
        if len(t) < 2 and not t.isdigit():
            continue
        if lang == "vi":
            if t in VI_STOP:
                continue
        else:
            if t in EN_STOP:
                continue
            if len(t) > 4 and t.endswith("ies"):
                t = t[:-3] + "y"
            elif len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
                t = t[:-1]
        out.append(t)
    feats = set(out)
    feats.update(a + " " + b for a, b in zip(out, out[1:]))
    return frozenset(feats)


def cluster_score(c, now):
    s = len(c["sources"])
    age_h = max(0.0, (now - c["first"]) / HOUR_MS)
    idle_h = max(0.0, (now - c["last"]) / HOUR_MS)
    return (s ** 1.5) / ((0.6 * age_h + 0.4 * idle_h + 2.0) ** 1.25)


# ============================================================ nguồn & kho tin
class Source:
    def __init__(self, d):
        self.id = d["id"]
        self.name = d["name"]
        self.short = d.get("short", d["name"])
        self.region = d["region"]
        self.lang = d["lang"]
        self.country = d.get("country", "")
        self.kind = d.get("kind", "")
        self.homepage = d.get("homepage", "")
        self.color = d.get("color", "#666666")
        self.domains = [x.lower() for x in d["domains"]]
        self.tz = VN_TZ if self.region == "vn" else timezone.utc
        self.feeds = []
        self.accepted = 0
        self.rejected = 0
        self.reject_reasons = {}
        self.latencies = deque(maxlen=60)

    def reject(self, reason):
        self.rejected += 1
        self.reject_reasons[reason] = self.reject_reasons.get(reason, 0) + 1


class Feed:
    def __init__(self, source, d, intervals):
        self.source = source
        self.url = d["url"]
        self.section = d.get("section", "latest")
        self.interval = int(d.get("every") or intervals.get(self.section, 60))
        self.etag = None
        self.last_modified = None
        self.next_due = time.time() + random.uniform(0, 1.5)
        self.busy = False
        self.fail = 0
        self.initialized = False
        self.last_check = None
        self.last_ok = None
        self.last_error = None
        self.checks = 0
        self.not_modified = 0
        self.resp_ms = None
        self.items = 0


def load_sources():
    with open(SOURCES_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    intervals = dict(DEFAULT_INTERVALS)
    intervals.update(cfg.get("intervals") or {})
    sources = {}
    for d in cfg["sources"]:
        if d.get("enabled", True) is False:
            continue
        s = Source(d)
        for fd in d["feeds"]:
            if fd.get("enabled", True) is not False:
                s.feeds.append(Feed(s, fd, intervals))
        if s.feeds:
            sources[s.id] = s
    return sources


class Store:
    def __init__(self, sources):
        self.sources = sources
        self.lock = threading.RLock()
        self.articles = {}
        self.features = {}
        self.index = {}
        self.clusters = {}
        self.title_keys = {}
        self.hot = []
        self.breaking = []
        self.started = now_ms()
        self.last_poll = None

    # ---------- gom nhóm
    def _weight(self, f, n):
        return math.log((n + 1) / (len(self.index.get(f, ())) + 1)) + 1.0

    def _find_cluster(self, art, feats):
        n = len(self.articles)
        lo, hi = art["ts"] - CLUSTER_WINDOW_MS, art["ts"] + CLUSTER_WINDOW_MS
        counts = {}
        for f in feats:
            ids = self.index.get(f)
            if not ids or len(ids) > 250:
                continue
            for i in ids:
                counts[i] = counts.get(i, 0) + 1
        if not counts:
            return None
        w = {f: self._weight(f, n) for f in feats}
        wa = sum(w.values())
        best, best_sim = None, 0.0
        for i, cnt in counts.items():
            if cnt < 2:
                continue
            b = self.articles.get(i)
            if b is None or b["lang"] != art["lang"] or not (lo <= b["ts"] <= hi):
                continue
            fb = self.features[i]
            inter = feats & fb
            if sum(1 for f in inter if " " not in f) < 2:
                continue
            wi = sum(w[f] for f in inter)
            wb = sum(self._weight(f, n) for f in fb)
            sim = wi / math.sqrt(wa * wb) if wa and wb else 0.0
            if sim > best_sim:
                best, best_sim = b, sim
        if best is not None and best_sim >= CLUSTER_THRESHOLD:
            return best["cid"]
        return None

    def _add(self, art):
        feats = title_features(art["title"], art["lang"])
        cid = self._find_cluster(art, feats) if feats else None
        if cid is None or cid not in self.clusters:
            cid = art["id"]
            self.clusters[cid] = {"cid": cid, "ids": [], "sources": {}, "first": art["ts"], "last": art["ts"]}
        c = self.clusters[cid]
        c["ids"].append(art["id"])
        prev = c["sources"].get(art["sid"])
        c["sources"][art["sid"]] = art["ts"] if prev is None else min(prev, art["ts"])
        c["first"] = min(c["first"], art["ts"])
        c["last"] = max(c["last"], art["ts"])
        art["cid"] = cid
        self.articles[art["id"]] = art
        self.features[art["id"]] = feats
        for f in feats:
            self.index.setdefault(f, set()).add(art["id"])
        self.title_keys[(art["sid"], norm_title(art["title"]))] = art["id"]
        return cid

    def _remove(self, aid):
        art = self.articles.pop(aid, None)
        if art is None:
            return
        for f in self.features.pop(aid, ()):
            ids = self.index.get(f)
            if ids:
                ids.discard(aid)
                if not ids:
                    del self.index[f]
        self.title_keys.pop((art["sid"], norm_title(art["title"])), None)
        c = self.clusters.get(art["cid"])
        if c:
            c["ids"] = [i for i in c["ids"] if i != aid]
            if not c["ids"]:
                del self.clusters[art["cid"]]
            else:
                members = [self.articles[i] for i in c["ids"] if i in self.articles]
                c["sources"] = {}
                for m in members:
                    p = c["sources"].get(m["sid"])
                    c["sources"][m["sid"]] = m["ts"] if p is None else min(p, m["ts"])
                c["first"] = min(m["ts"] for m in members)
                c["last"] = max(m["ts"] for m in members)

    # ---------- nhận tin từ một nguồn
    def ingest(self, feed, raws, initial):
        src = feed.source
        now = now_ms()
        min_ts = now - RETENTION_HOURS * HOUR_MS
        new_ids, upd_ids, touched = [], [], set()
        prepared = []
        for r in raws:
            if not r["title"] or len(r["title"]) < 8:
                src.reject("Thiếu tiêu đề")
                continue
            if not r["link"]:
                src.reject("Liên kết không hợp lệ")
                continue
            if not host_allowed(r["link"], src.domains):
                src.reject("Sai tên miền tòa soạn")
                continue
            ts, undated = r["ts"], r["ts"] is None
            if undated:
                if initial:
                    continue  # không biết tin cũ hay mới: bỏ qua ở lần quét đầu
                ts = now
            if ts > now + 5 * 60_000:
                ts = now  # giờ đăng ở tương lai: dùng giờ phát hiện
            if ts < min_ts:
                continue
            prepared.append((ts, undated, r))
        prepared.sort(key=lambda x: x[0])
        with self.lock:
            for ts, undated, r in prepared:
                link = canonical_url(r["link"])
                aid = article_id(link)
                ex = self.articles.get(aid)
                if ex is not None:
                    if ex["sid"] == src.id and src.region == "vn":
                        want = "intl" if feed.section == "world" else "vn" if feed.section == "domestic" else None
                        if want:
                            ex["rfix"] = True  # chuyên mục do chính tòa soạn xếp
                            if ex["region"] != want:
                                ex["region"] = want
                                upd_ids.append(aid)
                    continue
                if (src.id, norm_title(r["title"])) in self.title_keys:
                    continue
                rfix = True
                if src.region == "intl" or feed.section == "world":
                    region = "intl"
                elif feed.section == "domestic":
                    region = "vn"
                else:
                    region, rfix = classify_vi(r["title"], r["cats"]), False
                art = {
                    "id": aid, "sid": src.id, "title": r["title"], "summary": r["summary"],
                    "link": link, "image": r["image"], "ts": ts, "seen": now, "region": region,
                    "rfix": rfix, "lang": src.lang, "cid": None, "init": bool(initial), "undated": undated,
                }
                touched.add(self._add(art))
                new_ids.append(aid)
                src.accepted += 1
                if not initial and not undated:
                    src.latencies.append(max(0, now - ts))
            if len(self.articles) > MAX_ARTICLES:
                for a in sorted(self.articles.values(), key=lambda a: a["ts"])[: len(self.articles) - MAX_ARTICLES]:
                    self._remove(a["id"])
            if not new_ids and not upd_ids:
                return None
            self.compute_hot(now)
            arts = [self.articles[i] for i in new_ids + upd_ids if i in self.articles]
            touched.update(a["cid"] for a in arts)
            clusters = {}
            for cid in touched | set(self.hot):
                c = self.clusters.get(cid)
                if c and len(c["sources"]) >= 2:
                    clusters[cid] = self.cluster_json(c, now)
            return {"type": "articles", "articles": [dict(a) for a in arts], "clusters": clusters,
                    "hot": list(self.hot), "breaking": list(self.breaking), "now": now}

    # ---------- tin nóng
    def compute_hot(self, now=None):
        now = now or now_ms()
        ranked = []
        for c in self.clusters.values():
            if len(c["sources"]) < 2 or now - c["last"] > HOT_WINDOW_MS:
                continue
            ranked.append((cluster_score(c, now), c["cid"]))
        ranked.sort(reverse=True)
        self.hot = [cid for _, cid in ranked[:60]]
        self.breaking = [cid for cid in self.hot if self.is_breaking(self.clusters[cid], now)][:6]

    @staticmethod
    def is_breaking(c, now):
        return len(c["sources"]) >= BREAKING_MIN_SOURCES and now - c["first"] <= BREAKING_WINDOW_MS

    def cluster_json(self, c, now):
        members = sorted((self.articles[i] for i in c["ids"] if i in self.articles), key=lambda a: a["ts"])
        lead = next((m for m in members if m.get("image")), members[0] if members else None)
        return {
            "cid": c["cid"], "ids": [m["id"] for m in members][:40],
            "s": [sid for sid, _ in sorted(c["sources"].items(), key=lambda x: x[1])],
            "n": len(members), "first": c["first"], "last": c["last"],
            "score": round(cluster_score(c, now), 4), "brk": self.is_breaking(c, now),
            "lead": lead["id"] if lead else None,
        }

    def hot_message(self):
        with self.lock:
            now = now_ms()
            old = (list(self.hot), list(self.breaking))
            self.compute_hot(now)
            if old == (self.hot, self.breaking):
                return None
            clusters = {cid: self.cluster_json(self.clusters[cid], now) for cid in self.hot}
            return {"type": "hot", "hot": list(self.hot), "breaking": list(self.breaking),
                    "clusters": clusters, "now": now}

    def prune(self):
        with self.lock:
            cutoff = now_ms() - RETENTION_HOURS * HOUR_MS
            old = [a["id"] for a in self.articles.values() if a["ts"] < cutoff]
            for aid in old:
                self._remove(aid)
            return len(old)

    # ---------- dữ liệu cho trình duyệt
    def sources_status(self):
        now = now_ms()
        with self.lock:
            counts, last_hour = {}, {}
            for a in self.articles.values():
                counts[a["sid"]] = counts.get(a["sid"], 0) + 1
                if now - a["ts"] <= HOUR_MS:
                    last_hour[a["sid"]] = last_hour.get(a["sid"], 0) + 1
        out = []
        for s in self.sources.values():
            feeds = s.feeds
            checked = [f for f in feeds if f.last_check]
            failing = [f for f in feeds if f.fail > 0]
            if not checked:
                status = "pending"
            elif failing and len(failing) == len(feeds):
                status = "error"
            elif failing:
                status = "partial"
            else:
                status = "ok"
            lat = sorted(s.latencies)
            resp = [f.resp_ms for f in feeds if f.resp_ms is not None]
            out.append({
                "id": s.id, "name": s.name, "short": s.short, "region": s.region, "lang": s.lang,
                "country": s.country, "kind": s.kind, "homepage": s.homepage, "color": s.color,
                "domains": s.domains, "status": status,
                "error": next((f.last_error for f in failing if f.last_error), None),
                "lastCheck": max((f.last_check for f in checked), default=None),
                "lastOk": max((f.last_ok for f in feeds if f.last_ok), default=None),
                "feeds": len(feeds), "interval": min(f.interval for f in feeds),
                "checks": sum(f.checks for f in feeds), "notModified": sum(f.not_modified for f in feeds),
                "respMs": int(sum(resp) / len(resp)) if resp else None,
                "latencyMs": lat[len(lat) // 2] if lat else None, "latencySamples": len(lat),
                "count": counts.get(s.id, 0), "lastHour": last_hour.get(s.id, 0),
                "accepted": s.accepted, "rejected": s.rejected, "rejectReasons": dict(s.reject_reasons),
            })
        return out

    def status_message(self):
        return {"type": "status", "sources": self.sources_status(), "meta": self.meta()}

    def meta(self):
        return {"started": self.started, "lastPoll": self.last_poll, "now": now_ms(), "version": VERSION,
                "total": len(self.articles), "retentionHours": RETENTION_HOURS,
                "breakingMinSources": BREAKING_MIN_SOURCES}

    def snapshot(self):
        with self.lock:
            now = now_ms()
            self.compute_hot(now)
            arts = sorted(self.articles.values(), key=lambda a: a["ts"], reverse=True)[:SNAPSHOT_LIMIT]
            arts = [dict(a) for a in arts]
            clusters = {cid: self.cluster_json(c, now) for cid, c in self.clusters.items() if len(c["sources"]) >= 2}
            hot, breaking = list(self.hot), list(self.breaking)
        return {"articles": arts, "clusters": clusters, "hot": hot, "breaking": breaking,
                "sources": self.sources_status(), "meta": self.meta()}

    # ---------- lưu / nạp bộ nhớ đệm
    def save(self):
        with self.lock:
            arts = [{k: a[k] for k in ("id", "sid", "title", "summary", "link", "image", "ts", "seen",
                                       "region", "rfix", "lang", "undated")} for a in self.articles.values()]
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "saved": now_ms(), "articles": arts}, f, ensure_ascii=False)
        os.replace(tmp, CACHE_FILE)

    def load(self):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return 0
        except Exception as e:
            log("Không đọc được bộ nhớ đệm (%s), bắt đầu mới." % e)
            return 0
        cutoff = now_ms() - RETENTION_HOURS * HOUR_MS
        n = 0
        with self.lock:
            for a in sorted(data.get("articles", []), key=lambda a: a.get("ts", 0)):
                src = self.sources.get(a.get("sid"))
                if not src or a.get("ts", 0) < cutoff or a.get("id") in self.articles:
                    continue
                link = safe_url(a.get("link"))
                if not link or not host_allowed(link, src.domains):
                    continue
                a = dict(a, link=link, image=safe_url(a.get("image")) if a.get("image") else None,
                         lang=src.lang, cid=None, init=True, rfix=bool(a.get("rfix")))
                if src.region == "intl":
                    a["region"], a["rfix"] = "intl", True
                elif not a["rfix"]:
                    a["region"] = classify_vi(a.get("title", ""), [])
                self._add(a)
                n += 1
            self.compute_hot()
        return n


# ============================================================ quét nguồn
def http_get(feed):
    headers = {
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    }
    if feed.etag:
        headers["If-None-Match"] = feed.etag
    if feed.last_modified:
        headers["If-Modified-Since"] = feed.last_modified
    req = urllib.request.Request(feed.url, headers=headers)
    t0 = time.time()
    try:
        resp = urllib.request.urlopen(req, timeout=FETCH_TIMEOUT)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, None, None, None, (time.time() - t0) * 1000
        raise
    with resp:
        body = resp.read(MAX_FEED_BYTES + 1)
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        etag = resp.headers.get("ETag")
        lm = resp.headers.get("Last-Modified")
    ms = (time.time() - t0) * 1000
    if len(body) > MAX_FEED_BYTES:
        raise ValueError("Phản hồi quá lớn")
    return 200, decompress_body(body, enc, MAX_FEED_BYTES * 4), etag, lm, ms


def decompress_body(body, enc, limit):
    """Giải nén gzip/deflate, có giới hạn kích thước (chống "bom nén").
    Một số máy chủ gửi gzip cả khi không được hỏi, nên nhận diện theo byte đầu."""
    if body[:2] == b"\x1f\x8b":
        modes = (16 + zlib.MAX_WBITS,)
    elif "deflate" in enc:
        modes = (zlib.MAX_WBITS, -zlib.MAX_WBITS)
    else:
        return body
    for wbits in modes:
        d = zlib.decompressobj(wbits)
        try:
            out = d.decompress(body, limit)
        except zlib.error:
            continue
        if d.unconsumed_tail:
            raise ValueError("Phản hồi giải nén quá lớn")
        return out
    raise ValueError("Dữ liệu nén bị lỗi")


def short_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP %d" % e.code
    if isinstance(e, urllib.error.URLError):
        return "Không kết nối được (%s)" % (e.reason,)
    if isinstance(e, ET.ParseError):
        return "RSS lỗi định dạng"
    return (str(e) or type(e).__name__)[:120]


class Poller:
    def __init__(self, store, on_message):
        self.store = store
        self.on_message = on_message
        self.feeds = [f for s in store.sources.values() for f in s.feeds]
        self.pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="feed")
        self.status_dirty = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, name="poller", daemon=True).start()

    def _loop(self):
        while not STOP.is_set():
            t = time.time()
            for f in self.feeds:
                if not f.busy and t >= f.next_due:
                    f.busy = True
                    self.pool.submit(self._run, f)
            STOP.wait(0.5)

    def _run(self, f):
        src = f.source
        try:
            f.checks += 1
            code, body, etag, lm, ms = http_get(f)
            f.resp_ms = int(ms)
            if code == 304:
                f.not_modified += 1
                msg = None
            else:
                raws = parse_feed(body, src.tz)
                f.items = len(raws)
                msg = self.store.ingest(f, raws, initial=not f.initialized)
                f.etag, f.last_modified = etag, lm   # chỉ nhớ ETag khi đã đọc thành công
                if msg:
                    n_new = sum(1 for a in msg["articles"] if a["sid"] == src.id and a["seen"] == msg["now"])
                    if n_new and f.initialized:
                        log("%-16s +%d tin mới (%d ms)" % (src.short, n_new, ms))
            f.initialized = True
            f.fail = 0
            f.last_error = None
            f.last_ok = now_ms()
            f.next_due = time.time() + f.interval * random.uniform(0.9, 1.1)
            if msg:
                self.on_message(msg)
        except Exception as e:
            f.fail += 1
            f.last_error = short_error(e)
            backoff = min(900, f.interval * (2 ** min(f.fail, 4)))
            f.next_due = time.time() + backoff * random.uniform(0.9, 1.1)
            if f.fail in (1, 3) or f.fail % 10 == 0:
                log("%-16s lỗi: %s (thử lại sau %ds)" % (src.short, f.last_error, backoff))
        finally:
            f.last_check = now_ms()
            self.store.last_poll = f.last_check
            f.busy = False
            self.status_dirty.set()


# ============================================================ đọc bài ngay trong ứng dụng
# Khi người đọc bấm vào một tin, máy chủ tải trang bài của tòa soạn (chỉ tên miền trong danh sách trắng,
# kể cả khi trang chuyển hướng), lọc lấy phần nội dung chính rồi trả về dạng VĂN BẢN THUẦN có cấu trúc:
# đoạn văn, tiêu đề phụ, ảnh kèm chú thích, danh sách, trích dẫn, bảng. Mã HTML/script của trang gốc
# không bao giờ được chuyển tới trình duyệt.
READ_MAX_BYTES = 5 * 1024 * 1024
READ_TIMEOUT = 15
READ_CACHE_SIZE = 160
READ_TTL_OK = 1800           # nhớ bài đã tải trong 30 phút
READ_TTL_FAIL = 300
READ_BLOCK_SECONDS = 1800    # tòa soạn chặn tải tự động: 30 phút sau mới thử lại
READ_PARALLEL = 4
READ_PER_MINUTE = 90         # giới hạn lượt tải trang bài mỗi phút, tránh làm phiền máy chủ tòa soạn
MAX_BLOCKS = 400
MAX_IMAGES = 40

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIP_CONTENT = frozenset("script style noscript template svg math iframe object embed canvas video audio "
                          "select textarea button map dialog".split())
_MEDIA = frozenset("iframe object embed video audio".split())
_JUNK_TAGS = frozenset("nav aside footer header form menu input label fieldset legend head".split())
_INLINE = frozenset("a abbr b bdi bdo cite code data dfn em font i kbd mark q s samp small span strong sub sup "
                    "time u var br img picture source wbr del ins".split())
_P_CLOSERS = frozenset("address article aside blockquote details div dl fieldset figcaption figure footer form "
                       "h1 h2 h3 h4 h5 h6 header hr main menu nav ol p pre section table ul".split())
_BREAKS = frozenset("p div li h1 h2 h3 h4 h5 h6 tr figcaption blockquote pre section article ul ol dl dt dd "
                    "table figure".split())
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
_TOP_TAGS = frozenset(("#root", "html", "body"))
_JUNK_ROLES = frozenset("navigation complementary banner contentinfo menu menubar dialog alertdialog search".split())
_MAX_DEPTH = 160
_TAG_BASE = {"div": 5, "pre": 3, "td": 3, "blockquote": 3, "address": -3, "ol": -3, "ul": -3, "dl": -3,
             "dd": -3, "dt": -3, "li": -3, "form": -3, "th": -5, "h1": -5, "h2": -5, "h3": -5, "h4": -5,
             "h5": -5, "h6": -5}

_POS_RE = re.compile(r"article|body|content|entry|main|post|text|story|detail|fck|singular|cms", re.I)
# Tên lớp quen thuộc của khối nội dung bài trên các hệ quản trị báo chí: cộng thêm điểm.
_STRONG_RE = re.compile(
    r"article__body|article-body|articlebody|article-content|article__content|cms-body|detail-content|"
    r"detail__content|detail-cmain|fck_detail|singular-content|maincontent|story-body|storytext|"
    r"entry-content|post-content|rich-text|text-long|wysiwyg|content-detail|detail-body|body-text|"
    r"article-text|c-article-content|edittor-content|news-content|content-body", re.I)
_NEG_RE = re.compile(
    r"comment|footer|footnote|sidebar|related|relate|lienquan|lien-quan|share|social|sponsor|advert|"
    r"(?:^|[\s_-])ads?(?:$|[\s_-])|banner|promo|newslet|subscri|popup|modal|cookie|breadcrumb|"
    r"(?:^|[\s_-])(?:menu|nav|navbar|tags?|pager|pagination)(?:$|[\s_-])|keyword|widget|recommend|"
    r"outbrain|taboola|most-?(?:read|popular|viewed)|trending|rating|login|signup|toolbar|"
    r"author-?(?:bio|box|info)|masthead|copyright|disclaimer|byline|dateline", re.I)
_MAYBE_RE = re.compile(r"article|body|column|content|main|shadow|detail|story|text", re.I)
_CAPTION_RE = re.compile(r"caption|chu-?thich|credit|figcaption|desc", re.I)
_CAPBOX_RE = re.compile(r"caption|chu-?thich|(?:^|[\s_-])credit", re.I)
_CAP_JUNK_RE = re.compile(r"\b(?:hide|toggle|show) caption\b", re.I)
_HIDDEN_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_SOCIAL_RE = re.compile(r"twitter|instagram|tiktok|facebook|threads", re.I)
_JUNK_LINE_RE = re.compile(
    r"^(?:advertisement|skip advertisement|quảng cáo|story continues below|continue reading|read more|"
    r"read next|also read|see also|related:|watch:|listen:|xem thêm|đọc thêm|tin liên quan|bài liên quan|"
    r"xem tiếp|mời (?:quý )?(?:độc giả|bạn đọc)|theo dõi .{0,60} trên|click (?:here|để)|bấm (?:vào|để) "
    r"|share this|sign up|subscribe|đăng ký nhận|tải ứng dụng|download the|show more|load more|tweet url|"
    r"loading (?:twitter|instagram|youtube|facebook|tiktok|social)? ?content|this content is not available)",
    re.I)
_DATE_RE = re.compile(
    r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|"
    r"\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+\d{4}", re.I)
_DATE_WORDS = frozenset("""published updated posted originally on at by last modified first ngày thứ hai ba tư năm
sáu bảy chủ nhật cập nhật đăng lúc giờ gmt utc et edt est pt pdt bst cet cest am pm sun mon tue wed thu fri sat sunday
monday tuesday wednesday thursday friday saturday jan feb mar apr may jun jul aug sep sept oct nov dec january
february march april june july august september october november december""".split())
_tls = threading.local()    # _tls.strict = False: lượt lọc thứ hai, bỏ qua quy tắc theo tên lớp
_JUNK_HEAD_RE = re.compile(
    r"^(?:tin liên quan|bài liên quan|tin cùng chuyên mục|cùng chuyên mục|đọc thêm|xem thêm|tin mới|"
    r"tin nổi bật|tin đọc nhiều|bình luận|ý kiến bạn đọc|related|more on|more from|most (?:read|popular|viewed)|"
    r"recommended|read next|read more|you may also like|trending|explore more|top stories)", re.I)
_IMG_BAD_RE = re.compile(r"logo|icon|avatar|sprite|emoji|pixel|tracking|spacer|blank\.|placeholder|"
                         r"loading|1x1|transparent|grey\.gif|default-image|no-image|noimage|\.svg$", re.I)
_PRESTRIP_RE = re.compile(r"<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>|<!--.*?-->|"
                          r"<svg\b.*?</svg\s*>", re.I | re.S)
_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")
_LDJSON_RE = re.compile(r"""<script\b[^>]*application/ld\+json[^>]*>(.*?)</script\s*>""", re.I | re.S)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title\s*>", re.I | re.S)
_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?([A-Za-z0-9._-]+)""", re.I)
_PARA_SPLIT_RE = re.compile(r"\s*(?:</p>|<br\s*/?>|\n)\s*", re.I)
_LEAD_TAIL_RE = re.compile(r"\s*(?:Read more at|Đọc thêm tại|Xem thêm tại)\s+\S+\s*$", re.I)


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent", "depth", "keep")

    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = attrs
        self.children = []
        self.parent = parent
        self.depth = parent.depth + 1 if parent else 0
        self.keep = False    # tổ tiên của <main>: không bao giờ bị coi là phần thừa


class _TreeBuilder(HTMLParser):
    """Dựng cây HTML gọn, chịu được HTML lỗi (tự đóng <p>, <li>, <td>... như trình duyệt).
    Bỏ hẳn nội dung script/style/svg/form...; khung nhúng (video, iframe) được thay bằng một mốc #media."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {}, None)
        self.cur = self.root
        self.skip = None
        self.skip_depth = 0

    def _close(self, names, stops):
        n = self.cur
        while n is not self.root and n.tag not in stops:
            if n.tag in names:
                self.cur = n.parent
                return
            n = n.parent

    def _open(self, tag, attrs, void):
        if tag in _P_CLOSERS:
            n = self.cur
            while n is not self.root and n.tag in _INLINE:
                n = n.parent
            if n.tag == "p":
                self.cur = n.parent
        if tag == "li":
            self._close(("li",), ("ul", "ol", "menu", "table"))
        elif tag in ("dt", "dd"):
            self._close(("dt", "dd"), ("dl",))
        elif tag == "tr":
            self._close(("tr",), ("table", "tbody", "thead", "tfoot"))
        elif tag in ("td", "th"):
            self._close(("td", "th"), ("tr", "table"))
        node = _Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag == "main":
            p = self.cur
            while p is not None and not p.keep:
                p.keep = True
                p = p.parent
        if not void and tag not in _VOID and node.depth < _MAX_DEPTH:
            self.cur = node

    def _skip_start(self, tag, void):
        if tag in _MEDIA:
            self.cur.children.append(_Node("#media", {}, self.cur))
        if not void and tag not in _VOID:
            self.skip, self.skip_depth = tag, 1

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip:
                self.skip_depth += 1
        elif tag in _SKIP_CONTENT:
            self._skip_start(tag, False)
        else:
            self._open(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        if self.skip:
            return
        if tag in _SKIP_CONTENT:
            self._skip_start(tag, True)
        else:
            self._open(tag, attrs, True)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip_depth -= 1
                if not self.skip_depth:
                    self.skip = None
            return
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        if self.skip or not data:
            return
        ch = self.cur.children
        if ch and type(ch[-1]) is str:
            ch[-1] += data
        else:
            ch.append(data)


def _parse_html(text):
    b = _TreeBuilder()
    try:
        b.feed(_PRESTRIP_RE.sub(" ", text))
        b.close()
    except Exception:
        pass  # HTML quá lỗi: dùng phần cây đã dựng được
    return b.root


def _attr_text(n):
    return n.attrs.get("class", "") + " " + n.attrs.get("id", "")


def _unlikely(n):
    """Phần chắc chắn không phải nội dung bài: menu, chân trang, quảng cáo, tin liên quan, phần bị ẩn..."""
    if n.tag in _JUNK_TAGS:
        return True
    a = n.attrs
    if not a:
        return False
    if "hidden" in a or a.get("aria-hidden") == "true" or a.get("role") in _JUNK_ROLES:
        return True
    if "elated" in a.get("type", "") or _HIDDEN_RE.search(a.get("style", "")):
        return True     # khung "tin liên quan" của các hệ quản trị nội dung báo Việt Nam
    if n.tag in ("body", "article", "main", "a") or n.keep or not getattr(_tls, "strict", True):
        return False
    cid = _attr_text(n)
    return bool(_NEG_RE.search(cid)) and not _MAYBE_RE.search(cid)


def _weight(n):
    w = 0
    for s in (n.attrs.get("class"), n.attrs.get("id")):
        if s:
            if _NEG_RE.search(s):
                w -= 25
            if _POS_RE.search(s):
                w += 25
    return w


def _norm_text(s):
    s = CTRL_RE.sub("", s.replace("\xa0", " "))
    lines = (" ".join(x.split()) for x in s.split("\n"))
    return unicodedata.normalize("NFC", "\n".join(x for x in lines if x))


_SRC_WS = str.maketrans("\n\r\t", "   ")   # xuống dòng trong mã nguồn HTML chỉ là khoảng trắng


def _gather(n, out):
    for ch in n.children:
        if type(ch) is str:
            out.append(ch.translate(_SRC_WS))
        elif ch.tag == "br":
            out.append("\n")
        elif ch.tag != "#media" and not _unlikely(ch):
            brk = ch.tag in _BREAKS
            out.append("\n" if brk else " " if ch.tag in ("td", "th") else "")
            _gather(ch, out)
            if brk:
                out.append("\n")


def _text(n):
    out = []
    _gather(n, out)
    return _norm_text("".join(out))


def _lens(n, memo):
    """(độ dài chữ, độ dài chữ nằm trong liên kết) của một nút, có ghi nhớ."""
    r = memo.get(n)
    if r is None:
        tl = ll = 0
        for ch in n.children:
            if type(ch) is str:
                tl += len(ch.strip())
            elif ch.tag != "#media" and not _unlikely(ch):
                a, b = _lens(ch, memo)
                tl += a
                ll += a if ch.tag == "a" else b
        r = memo[n] = (tl, ll)
    return r


def _link_density(n, memo):
    tl, ll = _lens(n, memo)
    return ll / tl if tl else 0.0


def _elements(n):
    return [c for c in n.children if type(c) is not str]


def _phrasing_only(n):
    return all(type(c) is str or c.tag in _INLINE for c in n.children)


def _is_card_list(n, memo):
    """Danh sách thẻ tin (tin liên quan, tin cùng chuyên mục): từ 3 <article> ngắn nằm cạnh nhau."""
    arts = [c for c in n.children if type(c) is not str and c.tag == "article"]
    return len(arts) >= 3 and sum(_lens(a, memo)[0] for a in arts) / len(arts) < 600


def _paragraphs(root, memo):
    out = []

    def walk(n):
        for ch in n.children:
            if type(ch) is str or ch.tag == "#media" or _unlikely(ch):
                continue
            if ch.tag in ("p", "pre", "figcaption") or \
                    (ch.tag in ("div", "section", "td", "blockquote", "article", "font") and _phrasing_only(ch)):
                out.append(ch)
            elif not _is_card_list(ch, memo):
                walk(ch)
    walk(root)
    return out


def _find_content(root, memo):
    """Tìm khối chứa nội dung bài (theo cách chấm điểm của Readability: đoạn văn dài, nhiều dấu phẩy,
    ít liên kết thì cộng điểm cho khối cha/ông)."""
    scores = {}
    ptext = {}          # tổng độ dài các đoạn văn nằm trong mỗi khối
    paras = set()
    for p in _paragraphs(root, memo):
        txt = _text(p)
        if len(txt) < 25:
            continue
        paras.add(p)
        sc = 1 + txt.count(",") + min(len(txt) // 100, 3)
        n, lvl = p.parent, 0
        while n is not None and n.tag not in _TOP_TAGS:
            ptext[n] = ptext.get(n, 0) + len(txt)
            if lvl < 5:
                if n not in scores:
                    strong = _STRONG_RE.search(_attr_text(n)) or n.attrs.get("itemprop") == "articleBody"
                    scores[n] = _TAG_BASE.get(n.tag, 0) + _weight(n) + (40 if strong else 0)
                scores[n] += sc / (1 if lvl == 0 else 2 if lvl == 1 else lvl * 3)
            n, lvl = n.parent, lvl + 1
    if not scores:
        return []
    for n in scores:
        scores[n] *= 1 - _link_density(n, memo)
    ranked = sorted(scores, key=scores.get, reverse=True)
    top = ranked[0]
    best = scores[top]
    if best <= 0:
        return []

    def ancestors(n):
        out = set()
        n = n.parent
        while n is not None:
            out.add(n)
            n = n.parent
        return out

    # Nội dung bị chia thành nhiều khối ngang điểm: dùng khối cha chung của chúng.
    alts = [ancestors(n) for n in ranked[1:5] if scores[n] / best >= 0.75]
    if len(alts) >= 3:
        p = top.parent
        while p is not None and p.tag not in _TOP_TAGS:
            if sum(p in s for s in alts) >= 3:
                top = p
                break
            p = p.parent
    # Điểm tăng khi đi lên: khối cha chứa thêm nội dung.
    last = scores.get(top, best)
    floor = last / 3
    p = top.parent
    while p is not None and p.tag not in _TOP_TAGS:
        if p in scores:
            if scores[p] < floor:
                break
            if scores[p] > last:
                top = p
                break
            last = scores[p]
        p = p.parent
    # Ngược lại, một khối con chứa gần hết chữ: dùng khối con (bỏ ngày giờ, nút tặng sao, hộp đăng ký... nằm cạnh).
    while True:
        kids = [c for c in _elements(top) if c in ptext and c not in paras]
        if not kids:
            break
        k = max(kids, key=ptext.get)
        if ptext[k] < 0.8 * ptext.get(top, 0):
            break
        top = k
    # Khối là con duy nhất: lấy khối cha để gom được các phần nằm cạnh.
    while top.parent is not None and top.parent.tag not in _TOP_TAGS and \
            len(_elements(top.parent)) == 1 and not any(type(c) is str and c.strip() for c in top.parent.children):
        top = top.parent
    parent = top.parent
    if parent is None or top.tag in _TOP_TAGS:
        return [top]
    top_score = scores.get(top, best)
    threshold = max(10, top_score * 0.2)
    picked = []
    for sib in _elements(parent):
        if sib is top:
            picked.append(sib)
            continue
        if sib.tag == "#media" or _unlikely(sib):
            continue
        bonus = top_score * 0.2 if sib.attrs.get("class") and sib.attrs.get("class") == top.attrs.get("class") else 0
        if sib in scores and scores[sib] + bonus >= threshold and ptext.get(sib, 0) >= 80:
            picked.append(sib)
        elif sib.tag == "p":
            txt = _text(sib)
            ld = _link_density(sib, memo)
            if (len(txt) > 80 and ld < 0.25) or (0 < len(txt) <= 80 and ld == 0 and re.search(r"\.( |$)", txt)):
                picked.append(sib)
    return picked


def _cmp_key(s):
    return " ".join(WORD_RE.findall((s or "").lower()))


def _is_dateline(t):
    """Dòng chỉ ghi ngày giờ đăng/cập nhật ("05/12/2026 23:11 GMT+7", "Published on 5 December 2026")."""
    if len(t) > 160 or not _DATE_RE.search(t):
        return False
    other = [w for w in re.findall(r"[^\W\d_]+", t.lower()) if w not in _DATE_WORDS]
    return len(other) <= 3


def _same_text(a, b):
    a, b = _cmp_key(a), _cmp_key(b)
    if not a or not b:
        return False
    n = min(len(a), len(b), 150)
    return a == b or (n >= 40 and a[:n] == b[:n])


def _bigrams(s):
    w = _cmp_key(s).split()
    return [w[i] + " " + w[i + 1] for i in range(len(w) - 1)]


def _near_dup(a, b):
    """Hai đoạn gần như trùng nhau, ví dụ sapo và đoạn mở bài chỉ khác vài chữ."""
    if _same_text(a, b):
        return True
    x, y = _bigrams(a), _bigrams(b)
    if len(x) > len(y):
        x, y = y, x
    if len(x) < 8 or len(y) > 2 * len(x):
        return False
    ys = set(y)
    return sum(1 for g in x if g in ys) >= 0.75 * len(x)


def _best_srcset(v):
    best, best_w = None, -1.0
    for part in re.split(r",\s+", v.strip()):
        bits = part.split()
        if not bits:
            continue
        w = 0.0
        if len(bits) > 1 and bits[1][-1:] in ("w", "x"):
            try:
                w = float(bits[1][:-1]) * (1000 if bits[1].endswith("x") else 1)
            except ValueError:
                w = 0.0
        if best is None or (best_w < w <= 1600):
            best, best_w = bits[0], w
    return best


def _img_url(n, base):
    a = n.attrs
    for k in ("width", "height"):
        m = re.match(r"\s*(\d+)", a.get(k, ""))
        if m and int(m.group(1)) < 100:
            return None   # biểu tượng, ảnh đệm
    for k in ("data-src", "data-original", "data-lazy-src", "data-lazy", "data-url", "data-full-url",
              "data-srcset", "srcset", "src"):
        v = (a.get(k) or "").strip()
        if not v:
            continue
        if "srcset" in k:
            v = _best_srcset(v) or ""
        if not v or v.startswith("data:") or not re.search(r"[./]", v):
            continue
        u = safe_url(urljoin(base, v))
        if u and not _IMG_BAD_RE.search(urlparse(u).path):
            return u
    return None


def _img_key(u):
    return urlparse(u).path.rsplit("/", 1)[-1].lower() or u


class _Blocks:
    """Chuyển khối nội dung đã chọn thành danh sách khối văn bản thuần."""

    def __init__(self, base, title, memo):
        self.base = base
        self.title = title
        self.memo = memo
        self.blocks = []
        self.run = []
        self.seen = set()
        self.n_img = 0
        self.top_cap = ""

    def add(self, b):
        if len(self.blocks) >= MAX_BLOCKS:
            return
        last = self.blocks[-1] if self.blocks else None
        if last and last["t"] == b["t"] and last.get("x") == b.get("x") and last.get("src") == b.get("src"):
            return
        self.blocks.append(b)

    def node(self, n, top=False):
        if type(n) is str:
            self.run.append(n)
            return
        t = n.tag
        if t == "#media":
            self.flush()
            self.media()
            return
        if not top and _unlikely(n):
            return
        if t in _INLINE:
            self.run.append(n)
            return
        self.flush()
        if t in _HEADINGS:
            self.heading(n)
        elif t == "figure":
            self.figure(n)
        elif t in ("ul", "ol"):
            self.listing(n)
        elif t == "blockquote":
            self.quote(n)
        elif t == "table":
            self.table(n)
        elif t in ("p", "pre"):
            self.run.extend(n.children)
            self.flush()
        elif t == "figcaption" or (not top and _CAPBOX_RE.search(_attr_text(n))):
            # chú thích ảnh đặt ngoài <figure>: gắn vào ảnh ngay trước
            cap = _CAP_JUNK_RE.sub("", _text(n).replace("\n", " ")).strip()
            last = self.blocks[-1] if self.blocks else None
            if cap and last and last["t"] == "img" and not last.get("cap"):
                last["cap"] = cap[:600]
            elif cap and not self.blocks and not self.top_cap:
                self.top_cap = cap[:600]   # chú thích của ảnh đầu bài (ảnh đó hiện riêng ở trên)
            # chú thích mồ côi (ảnh không lấy được) thì bỏ
        elif t != "hr":
            if not top and (self.junk_box(n) or _is_card_list(n, self.memo)):
                return
            for ch in n.children:
                self.node(ch)
            self.flush()

    def junk_box(self, n):
        tl, ll = _lens(n, self.memo)
        if not tl:
            return False
        ld = ll / tl
        return (ld > 0.5 and tl < 3000) or (_weight(n) < 0 and ld > 0.2)

    def _inline(self, x, parts, imgs, st, bold, link):
        if type(x) is str:
            k = len(x.strip())
            if k:
                st[0] += k
                st[1] += k if bold else 0
                st[2] += k if link else 0
            parts.append(x.translate(_SRC_WS))
            return
        t = x.tag
        if t == "br":
            parts.append("\n")
            return
        if t == "img":
            imgs.append(x)
            return
        if t == "#media" or _unlikely(x):
            return
        brk = t in _BREAKS
        if brk:
            parts.append("\n")
        bold = bold or t in ("b", "strong") or (t in _HEADINGS)
        link = link or t == "a"
        for ch in x.children:
            self._inline(ch, parts, imgs, st, bold, link)
        if brk:
            parts.append("\n")
        elif "location-stamp" in x.attrs.get("class", ""):
            parts.append(" - ")     # nhãn địa danh đầu bài của VnExpress ("Mỹ - Một hiệu trưởng...")

    def flush(self):
        run, self.run = self.run, []
        if not run:
            return
        parts, imgs, st = [], [], [0, 0, 0]
        for x in run:
            self._inline(x, parts, imgs, st, False, False)
        text = _norm_text("".join(parts))
        urls = [u for u in (_img_url(im, self.base) for im in imgs) if u]
        if urls and text and len(text) < 250:
            for i, u in enumerate(urls):
                self.image(u, text if i == len(urls) - 1 else None)
            return
        if text and not (len(text) < 120 and _JUNK_LINE_RE.match(text)) \
                and not (st[0] and st[2] / st[0] > 0.5 and len(text) < 300):
            b = {"t": "p", "x": text}
            if st[0] and st[1] >= 0.9 * st[0] and len(text) < 300:
                b["b"] = 1
            self.add(b)
        for u in urls:
            self.image(u)

    def image(self, u, cap=None):
        key = _img_key(u)
        if key in self.seen or self.n_img >= MAX_IMAGES:
            return
        self.seen.add(key)
        self.n_img += 1
        b = {"t": "img", "src": u}
        if cap:
            b["cap"] = cap[:600]
        self.add(b)

    def media(self, cap=None):
        if self.blocks and self.blocks[-1]["t"] == "media" and not cap:
            return
        b = {"t": "media"}
        if cap:
            b["cap"] = cap[:600]
        self.add(b)

    def _scan(self, n, imgs, caps, flags):
        for ch in n.children:
            if type(ch) is str:
                continue
            if ch.tag == "#media":
                flags["media"] = True
            elif _unlikely(ch):
                continue
            elif ch.tag == "img":
                imgs.append(ch)
            elif ch.tag == "figcaption" or (caps is not None and _CAPTION_RE.search(_attr_text(ch))):
                if caps is not None:
                    caps.append(ch)
            else:
                self._scan(ch, imgs, caps, flags)

    def figure(self, n):
        imgs, caps, flags = [], [], {}
        self._scan(n, imgs, caps, flags)
        cap = _CAP_JUNK_RE.sub("", _norm_text(" ".join(_text(c) for c in caps))).strip()
        urls = [u for u in (_img_url(im, self.base) for im in imgs) if u]
        if urls:
            for i, u in enumerate(urls):
                self.image(u, cap if i == len(urls) - 1 else None)
        elif flags.get("media"):
            self.media(cap)
        elif not imgs:
            for ch in n.children:      # khung trích dẫn, hộp thông tin...
                self.node(ch)
            self.flush()

    def heading(self, n):
        t = _text(n).replace("\n", " ")
        if not t or _same_text(t, self.title) or (len(t) < 60 and _JUNK_HEAD_RE.match(t)):
            return
        self.add({"t": "h", "x": t[:400]} if len(t) <= 300 else {"t": "p", "x": t})

    def listing(self, n):
        if _link_density(n, self.memo) > 0.5:
            return   # danh sách liên kết (tin liên quan, thẻ...)
        items = [t for t in (_text(li) for li in _elements(n) if li.tag == "li" and not _unlikely(li)) if t]
        if items:
            self.add({"t": "list", "o": 1 if n.tag == "ol" else 0, "items": [x[:3000] for x in items[:100]]})

    def quote(self, n):
        if _SOCIAL_RE.search(_attr_text(n)):
            self.media()
            return
        t = _text(n)
        if t and not (_link_density(n, self.memo) > 0.5 and len(t) < 300):
            self.add({"t": "q", "x": t[:5000]})

    def table(self, n):
        imgs, flags = [], {}
        self._scan(n, imgs, None, flags)
        text = _text(n)
        urls = [u for u in (_img_url(im, self.base) for im in imgs) if u]
        if urls and len(text) < 400:            # bảng chỉ dùng để đặt ảnh + chú thích
            for i, u in enumerate(urls):
                self.image(u, text.replace("\n", " ") if text and i == len(urls) - 1 else None)
            return
        if len(text) > 600 or urls:             # bảng dàn trang chứa cả bài
            for ch in n.children:
                self.node(ch)
            self.flush()
            return
        rows = []

        def collect(x):
            for ch in _elements(x):
                if ch.tag == "tr":
                    cells = [_text(c).replace("\n", " ") for c in _elements(ch) if c.tag in ("td", "th")]
                    if any(cells):
                        rows.append([c[:500] for c in cells[:8]])
                elif ch.tag in ("thead", "tbody", "tfoot"):
                    collect(ch)
        collect(n)
        if rows:
            self.add({"t": "table", "rows": rows[:60]})


def _page_meta(text):
    meta = {}
    for m in _META_RE.finditer(text, 0, 800_000):
        attrs = {k.lower(): html.unescape(a or b or c) for k, a, b, c in _ATTR_RE.findall(m.group(0))}
        key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
        if key and attrs.get("content") and key not in meta:
            meta[key] = attrs["content"]
    m = _TITLE_RE.search(text, 0, 800_000)
    if m:
        meta.setdefault("#title", m.group(1))
    ld = {}

    def objects(d, depth=0):
        if depth > 4:
            return
        if isinstance(d, list):
            for x in d:
                yield from objects(x, depth + 1)
        elif isinstance(d, dict):
            yield d
            for k in ("@graph", "mainEntity", "mainEntityOfPage"):
                if isinstance(d.get(k), (dict, list)):
                    yield from objects(d[k], depth + 1)

    for m in _LDJSON_RE.finditer(text):
        try:
            data = json.loads(m.group(1).strip(), strict=False)
        except ValueError:
            continue
        for obj in objects(data):
            t = obj.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(isinstance(x, str) and x.endswith(("Article", "Posting", "Report")) for x in types):
                if not ld or len(str(obj.get("articleBody") or "")) > len(str(ld.get("articleBody") or "")):
                    ld = obj
    return meta, ld


def _ld_names(v):
    out = []
    for x in (v if isinstance(v, list) else [v]):
        if isinstance(x, dict):
            x = x.get("name")
        if isinstance(x, str):
            x = clean_text(x, 80)
            if x and not x.lower().startswith("http") and x not in out:
                out.append(x)
    return ", ".join(out[:3])


def _ld_image(v):
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, dict):
        v = v.get("url") or v.get("contentUrl")
    return v if isinstance(v, str) else None


def extract_article(text, url):
    """Lọc nội dung chính của một trang bài báo. Trả về dict các khối văn bản thuần."""
    meta, ld = _page_meta(text)
    title = clean_text(meta.get("og:title") or ld.get("headline") or meta.get("#title") or "", 300)
    lead = clean_text(ld.get("description") if isinstance(ld.get("description"), str) else
                      meta.get("og:description") or meta.get("description") or "", 700)
    author = _ld_names(ld.get("author")) or _ld_names(meta.get("author") or meta.get("article:author") or "")
    image = safe_url(urljoin(url, meta.get("og:image") or _ld_image(ld.get("image")) or "")) \
        if (meta.get("og:image") or _ld_image(ld.get("image"))) else None
    published = parse_date(meta.get("article:published_time") or str(ld.get("datePublished") or ""), VN_TZ)

    def size(bs):
        return sum(len(b.get("x", "")) + len(b.get("cap", "")) + sum(len(i) for i in b.get("items", ()))
                   for b in bs)

    root = _parse_html(text)
    best_chars, out = -1, None
    try:
        # Lượt 1 bỏ các khối có tên lớp kiểu "sidebar", "related"...; nếu lấy được quá ít chữ (trang đặt tên
        # lớp khác thường) thì lượt 2 bỏ qua quy tắc theo tên lớp, như Readability.
        for strict in (True, False):
            _tls.strict = strict
            memo = {}
            o = _Blocks(url, title, memo)
            for n in _find_content(root, memo):
                o.node(n, top=True)
            o.flush()
            chars = size(o.blocks)
            if out is None or chars > best_chars * 2:
                best_chars, out = chars, o
            if chars >= 500:
                break
    finally:
        _tls.strict = True
    blocks = out.blocks

    body = ld.get("articleBody")
    if isinstance(body, str) and len(body) > max(400, best_chars * 2):
        # Không tách được khối nội dung: dùng bản văn bản tòa soạn khai báo trong dữ liệu có cấu trúc.
        paras = [clean_text(x) for x in _PARA_SPLIT_RE.split(body)]
        blocks = [{"t": "p", "x": x} for x in paras if x][:MAX_BLOCKS]

    # Bỏ dòng ngày giờ, đường dẫn trơ trọi, dòng "By ..." ở đầu bài.
    tidy = []
    for b in blocks:
        x = b.get("x", "")
        if b["t"] == "p" and (_is_dateline(x) or re.fullmatch(r"https?://\S+", x) or not re.search(r"[^\W_]", x) or (
                len(tidy) < 3 and len(x) < 150 and (x.lower().startswith("by ") or _same_text(x, author)))):
            continue
        tidy.append(b)
    blocks = tidy
    # Đoạn đầu trùng tiêu đề thì bỏ; trùng sapo thì giữ bản đầy đủ hơn làm sapo.
    for b in blocks[:3]:
        if b["t"] not in ("p", "h"):
            continue
        if _same_text(b["x"], title):
            b["drop"] = 1
        elif lead and _near_dup(b["x"], lead):
            if len(b["x"]) > len(lead):
                lead = b["x"]
            b["drop"] = 1
    blocks = [b for b in blocks if not b.pop("drop", 0)]
    while blocks and blocks[-1]["t"] == "h":
        blocks.pop()
    if image and (any(b["t"] == "img" for b in blocks[:4]) or _img_key(image) in out.seen):
        image = None
    words = sum(len(b.get("x", "").split()) + sum(len(i.split()) for i in b.get("items", ())) for b in blocks)
    return {
        "title": title, "lead": _LEAD_TAIL_RE.sub("", lead), "author": author, "image": image,
        "imageCap": out.top_cap if image else "", "published": published,
        "blocks": blocks, "chars": size(blocks), "words": words,
        "images": sum(1 for b in blocks if b["t"] == "img"),
    }


class ReadError(Exception):
    def __init__(self, code, msg=None):
        super().__init__(msg or code)
        self.code = code


READ_MESSAGES = {
    "blocked": "%s không cho phép ứng dụng tự tải nội dung bài.",
    "gone": "Bài không còn trên trang của %s.",
    "fetch": "Chưa tải được trang bài của %s.",
    "empty": "Không lấy được phần chữ của bài (có thể là bài video, ảnh hoặc trang trực tiếp của %s).",
    "type": "Liên kết của %s không phải trang bài viết.",
    "redirect": "Bài của %s chuyển hướng ra ngoài trang của tòa soạn.",
    "big": "Trang bài của %s quá lớn.",
}


class _WhitelistRedirect(urllib.request.HTTPRedirectHandler):
    """Chỉ đi theo chuyển hướng nếu vẫn nằm trong tên miền chính thức của tòa soạn."""

    def __init__(self, domains):
        super().__init__()
        self.domains = domains

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_url(newurl) or not host_allowed(newurl, self.domains):
            fp.close()
            raise ReadError("redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_page(url, src):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8" if src.lang == "vi" else "en;q=0.9,vi;q=0.6",
    })
    opener = urllib.request.build_opener(_WhitelistRedirect(src.domains))
    try:
        with opener.open(req, timeout=READ_TIMEOUT) as r:
            ctype = r.headers.get("Content-Type") or ""
            if ctype and "html" not in ctype.lower() and "xml" not in ctype.lower():
                raise ReadError("type")
            body = r.read(READ_MAX_BYTES + 1)
            enc = (r.headers.get("Content-Encoding") or "").lower()
            final = r.geturl()
    except ReadError:
        raise
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 451):
            raise ReadError("blocked", "HTTP %d" % e.code)
        raise ReadError("gone" if e.code in (404, 410) else "fetch", "HTTP %d" % e.code)
    except urllib.error.URLError as e:
        if isinstance(e.reason, (ConnectionResetError, ConnectionRefusedError)):
            raise ReadError("blocked", "kết nối bị từ chối")
        raise ReadError("fetch", short_error(e))
    except (ConnectionResetError, ConnectionRefusedError):
        raise ReadError("blocked", "kết nối bị từ chối")
    except (OSError, ValueError) as e:
        raise ReadError("fetch", short_error(e))
    if len(body) > READ_MAX_BYTES:
        raise ReadError("big")
    try:
        body = decompress_body(body, enc, READ_MAX_BYTES * 3)
    except ValueError:
        raise ReadError("big")
    m = _CHARSET_RE.search(ctype) or _CHARSET_RE.search(body[:4096].decode("ascii", "replace"))
    try:
        text = body.decode(m.group(1) if m else "utf-8", "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    return final if safe_url(final) else url, text


_read_cache = OrderedDict()
_read_lock = threading.Lock()
_read_slots = threading.BoundedSemaphore(READ_PARALLEL)
_read_times = deque()
_read_blocked = {}


def read_article(store, raw_url, fresh=False):
    """Trả về (mã HTTP, dict) cho /api/read. Chỉ đọc bài thuộc tên miền của nguồn trong danh sách trắng.
    fresh=True (người đọc bấm "Thử lại"): bỏ qua kết quả lỗi đã nhớ."""
    url = safe_url(raw_url)
    src = url and next((s for s in store.sources.values() if host_allowed(url, s.domains)), None)
    if not src:
        return 400, {"ok": False, "code": "bad", "error": "Liên kết không thuộc nguồn tin được duyệt."}
    key = canonical_url(url)
    now = time.time()
    with _read_lock:
        hit = _read_cache.get(key)
        if hit and hit[0] > now and not (fresh and not hit[1].get("ok")):
            _read_cache.move_to_end(key)
            return 200, hit[1]
        if _read_blocked.get(src.id, 0) > now:
            return 200, {"ok": False, "code": "blocked", "site": src.name,
                         "error": READ_MESSAGES["blocked"] % src.name}
        while _read_times and now - _read_times[0] > 60:
            _read_times.popleft()
        if len(_read_times) >= READ_PER_MINUTE:
            return 503, {"ok": False, "code": "busy", "error": "Máy chủ đang bận, hãy thử lại sau ít giây."}
        _read_times.append(now)
    if not _read_slots.acquire(timeout=20):
        return 503, {"ok": False, "code": "busy", "error": "Máy chủ đang bận, hãy thử lại sau ít giây."}
    t0 = time.time()
    try:
        final, text = _fetch_page(url, src)
        res = extract_article(text, final)
        if res["chars"] < 150 and res["images"] < 2:
            raise ReadError("empty")
        res.update(ok=True, url=final, site=src.name, sid=src.id, ms=int((time.time() - t0) * 1000))
        ttl = READ_TTL_OK
    except ReadError as e:
        res = {"ok": False, "code": e.code, "site": src.name, "error": READ_MESSAGES.get(e.code, "%s") % src.name}
        ttl = 60 if e.code == "fetch" else READ_TTL_FAIL
        if e.code == "blocked":
            with _read_lock:
                _read_blocked[src.id] = time.time() + READ_BLOCK_SECONDS
            log("Đọc bài: %s không cho tải tự động (%s), tạm ngưng thử %d phút." %
                (src.short, e, READ_BLOCK_SECONDS // 60))
    except Exception as e:  # lỗi bất ngờ khi lọc nội dung: không để hỏng cả yêu cầu
        log("Đọc bài lỗi (%s): %s" % (url, short_error(e)))
        res = {"ok": False, "code": "fetch", "site": src.name, "error": READ_MESSAGES["fetch"] % src.name}
        ttl = 60
    finally:
        _read_slots.release()
    with _read_lock:
        _read_cache[key] = (time.time() + ttl, res)
        _read_cache.move_to_end(key)
        while len(_read_cache) > READ_CACHE_SIZE:
            _read_cache.popitem(last=False)
    return 200, res


# ============================================================ đẩy tin tới trình duyệt (SSE)
CLIENTS = set()
CLIENTS_LOCK = threading.Lock()
RESYNC = 'data: {"type":"resync"}\n\n'


def broadcast(obj):
    data = "data: " + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n\n"
    with CLIENTS_LOCK:
        targets = list(CLIENTS)
    for q in targets:
        try:
            q.put_nowait(data)
        except queue.Full:
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
            try:
                q.put_nowait(RESYNC)
            except queue.Full:
                pass


CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json", ".png": "image/png", ".ico": "image/x-icon",
}
CSP = ("default-src 'self'; img-src 'self' https: http: data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


# ---------- biểu tượng PNG cho màn hình chính điện thoại (vẽ bằng mã, không cần tệp nhị phân)
def _png(width, height, rows):
    def chunk(kind, data):
        return (len(data).to_bytes(4, "big") + kind + data
                + (zlib.crc32(kind + data) & 0xFFFFFFFF).to_bytes(4, "big"))
    ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    raw = b"".join(b"\x00" + r for r in rows)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def make_icon_png(size):
    """Ô vuông đỏ, chữ "TN" trắng và chấm "trực tiếp", giống icon.svg."""
    bg, fg = (179, 18, 31), (255, 255, 255)
    bars = [(0.16, 0.31, 0.47, 0.41), (0.265, 0.31, 0.365, 0.73),   # chữ T
            (0.53, 0.31, 0.63, 0.73), (0.75, 0.31, 0.85, 0.73)]     # hai nét đứng chữ N
    ax, ay, bx, by = 0.58, 0.31, 0.80, 0.73                         # nét chéo chữ N
    dx, dy = bx - ax, by - ay
    seg_len = math.hypot(dx, dy)
    ss = 3  # khử răng cưa: lấy mẫu 3x3 mỗi điểm ảnh

    def inside(x, y):
        if (x - 0.80) ** 2 + (y - 0.18) ** 2 <= 0.06 ** 2:
            return True
        for x0, y0, x1, y1 in bars:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return True
        if 0.31 <= y <= 0.73 and 0.53 <= x <= 0.85:
            return abs((x - ax) * dy - (y - ay) * dx) / seg_len <= 0.052
        return False

    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            hit = sum(inside((px + (i + .5) / ss) / size, (py + (j + .5) / ss) / size)
                      for i in range(ss) for j in range(ss)) / (ss * ss)
            row += bytes(round(bg[k] + (fg[k] - bg[k]) * hit) for k in range(3))
        rows.append(bytes(row))
    return _png(size, size, rows)


ICON_SIZES = {"/icon-192.png": 192, "/icon-512.png": 512, "/apple-touch-icon.png": 180}
_icon_cache = {}
_snapshot_cache = {"t": 0.0, "raw": b"", "gz": b""}
_snapshot_lock = threading.Lock()


def snapshot_bytes(store):
    """Ảnh chụp toàn bộ tin, dùng chung trong 3 giây để nhiều người mở cùng lúc không làm nặng máy chủ."""
    with _snapshot_lock:
        if time.time() - _snapshot_cache["t"] > 3:
            raw = json.dumps(store.snapshot(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            _snapshot_cache.update(t=time.time(), raw=raw, gz=gzip.compress(raw, 6))
        return _snapshot_cache["raw"], _snapshot_cache["gz"]


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TinNhanh/" + VERSION
        sys_version = ""

        def log_message(self, fmt, *args):
            pass

        def _common_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)

        def _send(self, code, body, ctype, cache="no-cache", gz_body=None):
            gz = len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "") \
                and not ctype.startswith("image/png")
            if gz:
                body = gz_body or gzip.compress(body, 5)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            if gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self._common_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj):
            self._send(200, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                       "application/json; charset=utf-8", "no-store")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = urlparse(self.path).path
            try:
                if path == "/api/stream":
                    return self._sse()
                if path == "/api/snapshot":
                    raw, gz = snapshot_bytes(store)
                    return self._send(200, raw, "application/json; charset=utf-8", "no-store", gz_body=gz)
                if path in ICON_SIZES:
                    if path not in _icon_cache:
                        _icon_cache[path] = make_icon_png(ICON_SIZES[path])
                    return self._send(200, _icon_cache[path], "image/png", "public, max-age=86400")
                if path == "/api/sources":
                    return self._json({"sources": store.sources_status(), "meta": store.meta()})
                if path == "/api/health":
                    return self._json({"ok": True, "app": APP_NAME, "version": VERSION})
                if path == "/api/read":
                    if self.command == "HEAD":
                        return self._send(405, b"", "text/plain; charset=utf-8")
                    qs = dict(parse_qsl(urlparse(self.path).query))
                    code, res = read_article(store, qs.get("u", ""), fresh=qs.get("fresh") == "1")
                    body = json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    return self._send(code, body, "application/json; charset=utf-8",
                                      "private, max-age=600" if res.get("ok") else "no-store")
                return self._static(path)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def _static(self, path):
            rel = unquote(path).lstrip("/") or "index.html"
            full = os.path.normpath(os.path.join(PUBLIC_DIR, rel))
            if not full.startswith(PUBLIC_DIR + os.sep) or not os.path.isfile(full):
                return self._send(404, "Không tìm thấy".encode("utf-8"), "text/plain; charset=utf-8")
            ext = os.path.splitext(full)[1].lower()
            with open(full, "rb") as f:
                body = f.read()
            self._send(200, body, CONTENT_TYPES.get(ext, "application/octet-stream"))

        def _sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self._common_headers()
            self.end_headers()
            q = queue.Queue(maxsize=500)
            with CLIENTS_LOCK:
                CLIENTS.add(q)
            try:
                self.wfile.write(b"retry: 3000\n\n")
                self.wfile.flush()
                while not STOP.is_set():
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        # nhịp tim dạng dữ liệu để trình duyệt biết kết nối còn sống (một số proxy giữ đệm)
                        msg = 'data: {"type":"ping","now":%d}\n\n' % now_ms()
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                with CLIENTS_LOCK:
                    CLIENTS.discard(q)

    return Handler


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Trình duyệt đóng kết nối khi tải lại trang: bình thường, không cần in lỗi.
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def keep_awake():
    """Gói Free của Render cho máy chủ ngủ sau 15 phút không có truy cập (lần mở sau phải chờ ~1 phút
    và việc quét tin bị dừng). Khi KEEP_AWAKE=1, máy chủ tự gọi địa chỉ công khai của chính nó mỗi
    10 phút để luôn thức. Chạy liên tục cả tháng dùng ~744 giờ, nằm trong hạn mức 750 giờ miễn phí."""
    if os.environ.get("KEEP_AWAKE", "").strip().lower() not in ("1", "true", "yes", "on"):
        return
    base = os.environ.get("KEEP_AWAKE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    if not base and os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
        base = "https://" + os.environ["RENDER_EXTERNAL_HOSTNAME"]
    if not base:
        log("KEEP_AWAKE đang bật nhưng chưa biết địa chỉ công khai: hãy đặt biến KEEP_AWAKE_URL.")
        return
    url = base.rstrip("/") + "/api/health"
    every = max(5, int(os.environ.get("KEEP_AWAKE_INTERVAL") or 600))
    log("Giữ máy chủ luôn thức: tự gọi %s mỗi %d giây." % (url, every))
    fails = 0
    while not STOP.wait(every):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                r.read()
            fails = 0
        except Exception as e:
            fails += 1
            if fails in (1, 5) or fails % 20 == 0:
                log("Không tự gọi được %s: %s" % (url, short_error(e)))


# ============================================================ chương trình chính
def ticker(store, poller):
    last_status = last_hot = 0.0
    last_prune = last_save = time.time()
    while not STOP.wait(1.0):
        t = time.time()
        try:
            if poller.status_dirty.is_set() and t - last_status >= 2:
                poller.status_dirty.clear()
                last_status = t
                broadcast(store.status_message())
            if t - last_hot >= 30:
                last_hot = t
                msg = store.hot_message()
                if msg:
                    broadcast(msg)
            if t - last_prune >= 300:
                last_prune = t
                removed = store.prune()
                if removed:
                    log("Đã dọn %d tin cũ hơn %d giờ." % (removed, RETENTION_HOURS))
            if t - last_save >= 120:
                last_save = t
                store.save()
        except Exception as e:  # không để luồng nền chết vì một lỗi lẻ
            log("Lỗi luồng nền: %s" % e)


def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                    help="địa chỉ lắng nghe (0.0.0.0 để xem từ điện thoại cùng mạng / chạy trên máy chủ đám mây)")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("PORT") or os.environ.get("NEWS_PORT") or 8686),
                    help="cổng (máy chủ đám mây thường tự đặt qua biến môi trường PORT)")
    ap.add_argument("--no-browser", action="store_true", help="không tự mở trình duyệt")
    args = ap.parse_args()

    sources = load_sources()
    store = Store(sources)
    loaded = store.load()
    n_feeds = sum(len(s.feeds) for s in sources.values())
    n_vn = sum(1 for s in sources.values() if s.region == "vn")
    log("%s v%s - %d nguồn (%d trong nước, %d quốc tế), %d kênh RSS." %
        (APP_NAME, VERSION, len(sources), n_vn, len(sources) - n_vn, n_feeds))
    if loaded:
        log("Đã nạp %d tin từ bộ nhớ đệm." % loaded)

    poller = Poller(store, broadcast)
    try:
        httpd = QuietServer((args.host, args.port), make_handler(store))
    except OSError as e:
        log("Không mở được cổng %d (%s). Thử: python server.py --port 9000" % (args.port, e))
        sys.exit(1)
    poller.start()
    threading.Thread(target=ticker, args=(store, poller), name="ticker", daemon=True).start()
    threading.Thread(target=lambda: [_icon_cache.setdefault(p, make_icon_png(s)) for p, s in ICON_SIZES.items()],
                     name="icons", daemon=True).start()
    threading.Thread(target=keep_awake, name="keep-awake", daemon=True).start()

    url = "http://%s:%d/" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host, args.port)
    log("Đang chạy tại: %s   (Ctrl+C để dừng)" % url)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        STOP.set()
        log("Đang dừng, lưu bộ nhớ đệm...")
        try:
            store.save()
        except Exception as e:
            log("Không lưu được bộ nhớ đệm: %s" % e)
        httpd.server_close()


if __name__ == "__main__":
    main()
