#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Artifact 미리보기 패키징 (개발 C)

재현 빌드 결과(_site)에서 claude.ai Artifact 로 게시할 파일을 만든다. 게시는 오케스트레이터가 한다.

만드는 것 (미리보기 폴더, 매번 비우고 새로 만듦. 기본은 저장소와 같은 위치의 preview/)
  page.html   index.html 에서 doctype, html, head, body 태그를 뺀 본문.
              맨 앞에 <title>, 그 뒤에 <meta name="claude:viewport-fit-sides" content="cover">,
              이어서 head 의 meta description, preconnect, stylesheet 링크 (head 의 style, script 가 있으면 그 뒤),
              그 다음 body 내용. 상대 경로는 바꾸지 않는다.
  assets/..., posts.json
              게시할 부속 파일의 사본 (빌드를 다시 해도 미리보기 묶음이 바뀌지 않도록 복사해 둔다).
  files.json  게시 경로 -> 절대 소스 경로 (위 사본) 매핑. Artifact publish 의 files 인자로 그대로 쓴다.
              Artifact 가 받는 표준 웹 미디어 타입만 넣고, 나머지는 빼고 경고한다.

사용법
  python3 tools/package_preview.py                 # 공개용 빌드 결과(기본 ../build/_site)를 그대로 묶음
  python3 tools/package_preview.py --build         # 먼저 build.py --unpublished 를 ../build/_site-preview 에
                                                   # 실행(예시 글 보이게, 공개용 _site 는 그대로) 후 묶음
  python3 tools/package_preview.py --site DIR --out DIR

종료 코드: 오류가 있으면 1 (예: index.html 없음, 빌드 실패), 경고만 있으면 0.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

# 기본 경로: 저장소(tools 의 부모)와 같은 위치의 build/, preview/ (저장소 밖). 환경 변수로 바꿀 수 있다.
#   SITE_BUILD_DIR    공개용 빌드 결과 (build.py 기본 출력과 같음)
#   SITE_PREVIEW_BUILD_DIR  --build 때 쓰는 미리보기용 빌드 폴더 (공개용 _site 를 덮어쓰지 않음)
#   SITE_PREVIEW_DIR  미리보기 묶음 폴더
TOOLS = os.path.dirname(os.path.abspath(__file__))
WORK_DIR = os.path.dirname(os.path.dirname(TOOLS))
DEFAULT_SITE = os.environ.get("SITE_BUILD_DIR") or os.path.join(WORK_DIR, "build", "_site")
PREVIEW_BUILD = os.environ.get("SITE_PREVIEW_BUILD_DIR") or os.path.join(WORK_DIR, "build", "_site-preview")
DEFAULT_OUT = os.environ.get("SITE_PREVIEW_DIR") or os.path.join(WORK_DIR, "preview")

# Artifact 가 받는 표준 웹 미디어 타입 (확장자 기준)
WEB_TYPES = {
    ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json",
    ".map": "application/json", ".txt": "text/plain", ".csv": "text/csv", ".xml": "application/xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".avif": "image/avif", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
    ".mp4": "video/mp4", ".webm": "video/webm", ".ogg": "audio/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".m4a": "audio/mp4", ".pdf": "application/pdf",
}
TEXT_EXT = {".css", ".js", ".mjs", ".json", ".map", ".txt", ".csv", ".xml", ".svg"}
TEXT_LIMIT = 16 * 1024 * 1024
BIN_LIMIT = 15 * 1024 * 1024
PUBLISH_TOTAL_LIMIT = 64 * 1024 * 1024
PUBLISH_COUNT_LIMIT = 255
ALLOWED_SCRIPT_PREFIXES = (
    "https://cdnjs.cloudflare.com/",
    "https://cdn.jsdelivr.net/npm/",
    "https://unpkg.com/",
    "https://cdn.tailwindcss.com",
    "https://code.jquery.com/",
)
ALLOWED_STYLE_PREFIXES = ("https://fonts.googleapis.com/",)
HASH_RE = re.compile(r"^[A-Za-z0-9-]*$")


class Log:
    def __init__(self):
        self.items = []

    def error(self, msg):
        self.items.append(("오류", msg))

    def warn(self, msg):
        self.items.append(("경고", msg))

    def info(self, msg):
        self.items.append(("참고", msg))

    @property
    def has_error(self):
        return any(l == "오류" for l, _ in self.items)


def attr(tag: str, name: str):
    m = re.search(r"""\b%s\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""" % re.escape(name), tag, re.I)
    if not m:
        return None
    return next(g for g in m.groups()[1:] if g is not None)


def split_document(src: str, log: Log):
    head_m = re.search(r"<head\b[^>]*>(.*?)</head\s*>", src, re.S | re.I)
    body_m = re.search(r"<body\b([^>]*)>(.*)</body\s*>", src, re.S | re.I)
    if not head_m or not body_m:
        log.error("index.html 에서 <head> 또는 <body> 를 찾지 못했습니다.")
        return None, None, None
    html_m = re.search(r"<html\b([^>]*)>", src, re.I)
    if html_m and html_m.group(1).strip():
        log.info("<html%s> 의 속성은 page.html 에 남지 않습니다 (Artifact 가 문서 틀을 씌움)." % html_m.group(1))
    if body_m.group(1).strip():
        log.warn("<body%s> 의 속성은 page.html 에 남지 않습니다. 스타일이 body 속성에 기대면 확인하세요." % body_m.group(1))
    return head_m.group(1), body_m.group(2), html_m


def build_page(head: str, body: str, log: Log) -> str:
    title_m = re.search(r"<title\b[^>]*>.*?</title\s*>", head, re.S | re.I)
    if not title_m:
        log.error("<title> 이 없습니다.")
        title = "<title>미리보기</title>"
    else:
        title = title_m.group(0).strip()
    parts = [title, '<meta name="claude:viewport-fit-sides" content="cover">']
    kept, dropped = [], []
    # head 안 요소를 순서대로 훑는다
    for m in re.finditer(r"<(meta|link)\b[^>]*>|<(style|script)\b[^>]*>.*?</(style|script)\s*>|<title\b[^>]*>.*?</title\s*>|<!--.*?-->", head, re.S | re.I):
        tag = m.group(0)
        low = tag.lower()
        if low.startswith("<title") or low.startswith("<!--"):
            continue
        if low.startswith("<meta"):
            if (attr(tag, "name") or "").lower() == "description":
                kept.append(("meta", tag))
            else:
                dropped.append(tag)
        elif low.startswith("<link"):
            rel = (attr(tag, "rel") or "").lower().split()
            if "preconnect" in rel:
                kept.append(("preconnect", tag))
            elif "stylesheet" in rel:
                kept.append(("stylesheet", tag))
            else:
                dropped.append(tag)
        else:
            kept.append(("inline", tag))
            log.info("head 의 %s 요소를 링크 뒤에 그대로 넣었습니다." % low[1:6])
    order = {"meta": 0, "preconnect": 1, "stylesheet": 2, "inline": 3}
    for _, tag in sorted(kept, key=lambda x: order[x[0]]):
        parts.append(tag.strip())
    if not any(k == "meta" for k, _ in kept):
        log.warn("head 에 meta description 이 없습니다.")
    for d in dropped:
        log.info("head 에서 뺀 요소: %s" % (d if len(d) < 110 else d[:107] + "..."))
    return "\n".join(parts) + "\n" + body.strip("\n") + "\n"


def check_page(page: str, site: str, log: Log):
    for m in re.finditer(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", page, re.I):
        src = m.group(1)
        if re.match(r"^(https?:)?//", src):
            if not src.startswith(ALLOWED_SCRIPT_PREFIXES):
                log.error("허용되지 않은 외부 스크립트: %s (cdnjs.cloudflare.com, cdn.jsdelivr.net/npm/ 등 허용 CDN 만 가능)" % src)
            elif not re.search(r"[/@]\d+\.\d+\.\d+(/|$)", src):
                log.warn("외부 스크립트 주소에 정확한 버전이 없습니다: %s" % src)
            else:
                log.info("외부 스크립트(허용 CDN): %s" % src)
            if "marked" in src:
                log.warn("marked 라이브러리를 아직 불러옵니다: %s (R3: 의존 제거 대상)" % src)
        elif not os.path.exists(os.path.join(site, src.split("?")[0].split("#")[0])):
            log.error("페이지가 부르는 스크립트 파일이 빌드 결과에 없습니다: %s" % src)
    for m in re.finditer(r"<link\b[^>]*>", page, re.I):
        tag = m.group(0)
        rel = (attr(tag, "rel") or "").lower()
        href = attr(tag, "href") or ""
        if "stylesheet" in rel:
            if re.match(r"^(https?:)?//", href):
                if not href.startswith(ALLOWED_STYLE_PREFIXES):
                    log.error("허용되지 않은 외부 스타일시트: %s (Google Fonts 만 가능)" % href)
            elif not os.path.exists(os.path.join(site, href.split("?")[0])):
                log.error("스타일시트 파일이 빌드 결과에 없습니다: %s" % href)
    for m in re.finditer(r"""\b(?:href|src)\s*=\s*["']([^"'#][^"']*)["']""", page, re.I):
        ref = m.group(1)
        if re.match(r"^(https?:|mailto:|tel:|data:|//|javascript:)", ref, re.I):
            continue
        if ref.startswith("/"):
            log.warn("루트 절대 경로는 Artifact 에서 깨질 수 있습니다: %s (상대 경로 권장)" % ref)
            continue
        if not os.path.exists(os.path.join(site, ref.split("?")[0])):
            log.warn("페이지가 가리키는 파일이 빌드 결과에 없습니다: %s" % ref)
    for m in re.finditer(r"""\bhref\s*=\s*["']#([^"']*)["']""", page, re.I):
        if not HASH_RE.match(m.group(1)):
            log.error("주소의 #이름에 영문, 숫자, 하이픈 외 글자가 있습니다: #%s" % m.group(1))


def check_scripts(site: str, log: Log):
    js_dir = os.path.join(site, "assets", "js")
    if not os.path.isdir(js_dir):
        return
    for root, _d, files in os.walk(js_dir):
        for fn in files:
            if not fn.endswith(".js"):
                continue
            p = os.path.join(root, fn)
            with open(p, encoding="utf-8", errors="replace") as f:
                code = f.read()
            code_nc = re.sub(r"/\*.*?\*/|(?<![:\\])//[^\n]*", "", code, flags=re.S)
            for name in ("alert", "confirm", "prompt"):
                if re.search(r"(?<![\w.])(window\.)?%s\s*\(" % name, code_nc):
                    log.warn("%s 에서 %s() 를 씁니다. Artifact 에서는 동작하지 않습니다." % (os.path.relpath(p, site), name))
            if re.search(r"(?<![\w.])(window\.)?print\s*\(", code_nc):
                log.warn("%s 에서 print() 를 씁니다. Artifact 에서는 인쇄할 수 없습니다." % os.path.relpath(p, site))
            if re.search(r"\b(localStorage|sessionStorage)\b", code_nc) and not re.search(r"try\s*\{[^}]*(localStorage|sessionStorage)", code_nc, re.S):
                log.warn("%s 의 브라우저 저장소 사용이 try 로 감싸여 있는지 확인하세요 (미리보기에서 막힐 수 있음)." % os.path.relpath(p, site))


def check_posts_json(site: str, log: Log):
    p = os.path.join(site, "posts.json")
    if not os.path.exists(p):
        log.warn("posts.json 이 빌드 결과에 없습니다.")
        return
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        log.error("posts.json 이 올바른 JSON 이 아닙니다: %s" % e)
        return
    posts = data.get("posts") if isinstance(data, dict) else None
    if not isinstance(posts, list):
        log.warn("posts.json 에 posts 목록이 없습니다.")
        return
    log.info("posts.json: 글 %d개" % len(posts))
    for post in posts:
        pid = str(post.get("id", ""))
        if not HASH_RE.match(pid) or not pid:
            log.error("글 아이디 '%s' 는 주소(#post-아이디)에 쓸 수 없습니다 (영문, 숫자, 하이픈만)." % pid)
        body = str(post.get("html") or post.get("body") or "")
        for m in re.finditer(r"""href\s*=\s*["']#([^"']*)["']""", body):
            if not HASH_RE.match(m.group(1)):
                log.warn("글 '%s' 본문의 링크 #%s 는 Artifact 주소 규칙(영문, 숫자, 하이픈)에 맞지 않습니다." % (pid, m.group(1)))


def collect_files(site: str, log: Log):
    picked = []
    targets = []
    assets = os.path.join(site, "assets")
    if os.path.isdir(assets):
        for root, dirs, files in os.walk(assets):
            dirs.sort()
            for fn in sorted(files):
                targets.append(os.path.join(root, fn))
    else:
        log.warn("빌드 결과에 assets 폴더가 없습니다.")
    pj = os.path.join(site, "posts.json")
    if os.path.exists(pj):
        targets.append(pj)
    total = 0
    for full in targets:
        rel = os.path.relpath(full, site).replace(os.sep, "/")
        ext = os.path.splitext(full)[1].lower()
        if ext not in WEB_TYPES:
            log.warn("표준 웹 미디어 타입이 아니라 뺐습니다: %s" % rel)
            continue
        size = os.path.getsize(full)
        limit = TEXT_LIMIT if ext in TEXT_EXT else BIN_LIMIT
        if size > limit:
            log.error("파일이 Artifact 한도(%dMB)보다 큽니다: %s (%.1fMB)" % (limit // (1024 * 1024), rel, size / 1048576))
            continue
        if not re.match(r"^[A-Za-z0-9._/-]+$", rel):
            log.warn("파일 경로에 영문, 숫자, ., _, -, / 외 글자가 있습니다: %s" % rel)
        total += size
        picked.append((rel, full))
    if len(picked) > PUBLISH_COUNT_LIMIT:
        log.error("부속 파일이 %d개로 한 번 게시 한도(%d개)를 넘습니다." % (len(picked), PUBLISH_COUNT_LIMIT))
    if total > PUBLISH_TOTAL_LIMIT:
        log.error("부속 파일 합계가 %.1fMB 로 한 번 게시 한도(64MB)를 넘습니다." % (total / 1048576))
    return picked, total


def main(argv=None):
    ap = argparse.ArgumentParser(description="Artifact 미리보기 패키지 만들기")
    ap.add_argument("--site", default=None, help="빌드 결과 폴더 (기본: %s, --build 이면 %s)" % (DEFAULT_SITE, PREVIEW_BUILD))
    ap.add_argument("--out", default=DEFAULT_OUT, help="패키지 폴더, 매번 비우고 새로 만듦 (기본: %(default)s, 환경 변수 SITE_PREVIEW_DIR)")
    ap.add_argument("--build", action="store_true", help="먼저 build.py --unpublished 를 실행 (예시 글이 보이게)")
    ap.add_argument("--src", default=None, help="--build 때 넘길 사이트 소스 폴더")
    a = ap.parse_args(argv)
    log = Log()
    site = os.path.abspath(a.site or (PREVIEW_BUILD if a.build else DEFAULT_SITE))
    out = os.path.abspath(a.out)

    if a.build:
        cmd = [sys.executable, os.path.join(TOOLS, "build.py"), "--unpublished", "--quiet", "--dest", site]
        if a.src:
            cmd += ["--src", a.src]
        print("빌드: %s" % " ".join(cmd))
        r = subprocess.run(cmd)
        if r.returncode != 0:
            print("[오류] 빌드가 실패해 패키징하지 않습니다.")
            return 1

    index = os.path.join(site, "index.html")
    if not os.path.exists(index):
        print("[오류] %s 가 없습니다. 먼저 tools/build.py 를 실행하세요." % index)
        return 1
    if os.path.realpath(out) in ("/", os.path.realpath(site)) or os.path.realpath(site).startswith(os.path.realpath(out) + os.sep):
        print("[오류] --out 경로가 위험합니다: %s" % out)
        return 1

    with open(index, encoding="utf-8") as f:
        src = f.read()
    if not re.match(r"\s*<!doctype html", src, re.I):
        log.info("index.html 에 doctype 이 없습니다.")
    head, body, _ = split_document(src, log)
    if head is None:
        for lv, msg in log.items:
            print("[%s] %s" % (lv, msg))
        return 1
    page = build_page(head, body, log)
    check_page(page, site, log)
    check_scripts(site, log)
    check_posts_json(site, log)
    picked, total = collect_files(site, log)

    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    with open(os.path.join(out, "page.html"), "w", encoding="utf-8") as f:
        f.write(page)
    mapping = {}
    for rel, full in picked:
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(full, dst)
        mapping[rel] = dst
    with open(os.path.join(out, "files.json"), "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)

    page_size = len(page.encode("utf-8"))
    print("패키지: %s" % out)
    print("  page.html (%d바이트)" % page_size)
    print("  files.json: 부속 파일 %d개, 합계 %.1fKB" % (len(mapping), total / 1024))
    for rel in mapping:
        print("    %s" % rel)
    for lv, msg in sorted(log.items, key=lambda x: {"오류": 0, "경고": 1, "참고": 2}[x[0]]):
        print(("[%s] %s" % (lv, msg)).replace("\u00b7", "<U+00B7>").replace("\u2014", "<U+2014>"))
    print("게시(오케스트레이터): Artifact publish 에 file_path=%s, files=files.json 의 내용을 넘깁니다." % os.path.join(out, "page.html"))
    return 1 if log.has_error else 0


if __name__ == "__main__":
    sys.exit(main())
