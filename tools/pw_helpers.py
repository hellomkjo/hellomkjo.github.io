#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Playwright 도우미 (개발 C) : QA 와 개발자가 바로 쓰는 공통 함수

이 작업 환경은 네트워크가 대부분 막혀 있으므로:
  * CDN(cdnjs, jsDelivr, unpkg) 스크립트 요청은 주소에 적힌 라이브러리 이름과 버전에 맞는 로컬 사본으로 대체한다.
    예: .../ajax/libs/dompurify/3.4.18/purify.min.js, .../npm/dompurify@3.4.18/dist/purify.min.js
        -> <라이브러리 폴더>/dompurify-3.4.18/purify.min.js
    그 버전의 사본이 없으면 다른 버전으로 대신하지 않고 오류로 알린다 (log.errors, log.missing_libs,
    open_page 는 LocalLibraryMissing 예외).
  * Google Fonts(fonts.googleapis.com, fonts.gstatic.com) 요청은 중단한다 (대체 글꼴로 보임).
  * 그 밖의 외부 요청은 기본으로 중단하고 기록한다 (block_external=False 로 끌 수 있음).

라이브러리 폴더 (앞에 있는 것부터 찾음)
  * 환경 변수 SITE_LIBS_DIR (여러 개면 ':' 로 구분)
  * 없으면 저장소(이 파일이 있는 tools 의 부모)와 같은 위치의 libs 폴더
  폴더 안 구조: <이름>-<버전>/<파일> (예: dompurify-3.4.18/purify.min.js), 또는 npm 의
  node_modules/<이름>/ (package.json 버전이 같을 때만). 새 버전은 다음처럼 받는다:
    npm pack dompurify@3.4.18 && tar -xzf dompurify-3.4.18.tgz && cp package/dist/purify.min.js <폴더>/dompurify-3.4.18/

빠른 사용 예 (서버는 tools/serve.sh 로 먼저 띄움)

    import sys; sys.path.insert(0, "tools")   # 저장소 폴더에서 실행할 때
    from pw_helpers import browser_session, open_page, full_screenshot

    with browser_session() as browser:
        page, log = open_page(browser, "http://127.0.0.1:8800/#counseling", width=390, height=844)
        full_screenshot(page, "shots/m-counseling.png")
        print(log.summary())          # 콘솔 오류, pageerror, 실패 요청, 차단한 외부 요청
        assert not log.errors, log.errors
        page.context.close()

서버 없이 파일만으로 열기: open_page(browser, file_url("../build/_site/index.html"))
  (주의: file:// 에서는 fetch("posts.json") 가 막히므로 글 목록 검사는 serve.sh 로 띄운 주소를 쓴다)

명령줄로 스크린샷 한 장:
    python3 tools/pw_helpers.py http://127.0.0.1:8800/ /tmp/shot.png --width 390 --height 844
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from urllib.parse import urlparse

CHROME = os.environ.get("CHROME_PATH") or "/usr/bin/google-chrome"
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TOOLS_DIR)
WORK_DIR = os.path.dirname(REPO_DIR)


_LIB_SUBDIR_RE = re.compile(r"^[\w.-]+-\d+\.\d+\.\d+$")


def _looks_like_libs(d: str) -> bool:
    try:
        names = os.listdir(d)
    except OSError:
        return False
    return "node_modules" in names or any(_LIB_SUBDIR_RE.match(n) for n in names)


def lib_dirs() -> list:
    """라이브러리 사본 폴더 목록.

    SITE_LIBS_DIR 가 있으면 그것. 없으면 저장소의 부모 폴더부터 위로 올라가며 처음 만나는
    libs 폴더(안에 <이름>-<버전> 폴더나 node_modules 가 있는 것). git archive 로 다른 곳에 푼
    사본(예: QA 의 작업 폴더)에서 실행해도 원래 작업 폴더의 libs 를 찾게 하기 위해서다.
    """
    env = os.environ.get("SITE_LIBS_DIR")
    if env:
        return [d for d in env.split(os.pathsep) if d]
    d = WORK_DIR
    while True:
        cand = os.path.join(d, "libs")
        if os.path.isdir(cand) and _looks_like_libs(cand):
            return [cand]
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return [os.path.join(WORK_DIR, "libs")]


class LocalLibraryMissing(RuntimeError):
    """페이지가 부른 CDN 라이브러리의 같은 버전 로컬 사본이 없을 때."""


_CDN_PATTERNS = [
    # cdnjs: /ajax/libs/<이름>/<버전>/<경로>
    re.compile(r"^https?://cdnjs\.cloudflare\.com/ajax/libs/(?P<name>[^/]+)/(?P<ver>[^/]+)/(?P<path>.+)$"),
    # jsDelivr: /npm/<이름>@<버전>/<경로> (이름에 @scope/ 가능)
    re.compile(r"^https?://cdn\.jsdelivr\.net/npm/(?P<name>(?:@[^/]+/)?[^/@]+)@(?P<ver>[^/]+)/(?P<path>.+)$"),
    # unpkg: /<이름>@<버전>/<경로>
    re.compile(r"^https?://unpkg\.com/(?P<name>(?:@[^/]+/)?[^/@]+)@(?P<ver>[^/]+)/(?P<path>.+)$"),
]
EXACT_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def parse_cdn_url(url: str):
    """CDN 주소에서 (이름, 버전, 경로) 를 읽는다. CDN 주소가 아니면 None."""
    u = url.split("?", 1)[0].split("#", 1)[0]
    for rx in _CDN_PATTERNS:
        m = rx.match(u)
        if m:
            return m.group("name"), m.group("ver"), m.group("path")
    return None


def find_local_lib(name: str, version: str, path: str):
    """같은 이름, 같은 버전의 로컬 사본 경로. 없으면 None (다른 버전으로 대신하지 않음)."""
    base = os.path.basename(path)
    short = name.split("/")[-1]
    for d in lib_dirs():
        cands = [
            os.path.join(d, "%s-%s" % (short, version), base),
            os.path.join(d, "%s-%s" % (short, version), path),
            os.path.join(d, "%s-%s" % (short, version), "dist", base),
        ]
        nm = os.path.join(d, "node_modules", name)
        pj = os.path.join(nm, "package.json")
        if os.path.exists(pj):
            try:
                with open(pj, encoding="utf-8") as f:
                    if json.load(f).get("version") == version:
                        cands += [os.path.join(nm, path), os.path.join(nm, "dist", base), os.path.join(nm, base)]
            except (OSError, ValueError):
                pass
        for c in cands:
            if os.path.isfile(c):
                return c
    return None


def local_lib_for(url: str):
    """(로컬 경로 또는 None, 설명). CDN 주소가 아니면 (None, None)."""
    parsed = parse_cdn_url(url)
    if not parsed:
        return None, None
    name, ver, path = parsed
    if not EXACT_VERSION_RE.match(ver):
        return None, "%s 의 버전 '%s' 가 정확한 버전(예: 3.4.18)이 아닙니다" % (name, ver)
    local = find_local_lib(name, ver, path)
    if local:
        return local, "%s %s" % (name, ver)
    where = ", ".join(os.path.join(d, "%s-%s" % (name.split("/")[-1], ver), os.path.basename(path)) for d in lib_dirs())
    return None, "%s %s (%s) 의 로컬 사본이 없습니다. %s 에 두거나 SITE_LIBS_DIR 를 설정하세요" % (name, ver, os.path.basename(path), where)


FONT_HOSTS = ("fonts.googleapis.com", "fonts.gstatic.com")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "::1")

VIEWPORTS = {
    "desktop": (1280, 800),
    "laptop": (1024, 768),
    "tablet": (768, 1024),
    "mobile": (390, 844),
    "small": (320, 640),
}


@dataclass
class PageLog:
    """페이지 하나에서 모은 기록."""

    console: list = field(default_factory=list)  # (type, text, location)
    errors: list = field(default_factory=list)  # 콘솔 error 와 pageerror 메시지
    page_errors: list = field(default_factory=list)
    failed_requests: list = field(default_factory=list)  # (url, 이유)
    blocked: list = field(default_factory=list)  # 일부러 막은 요청 url
    replaced: list = field(default_factory=list)  # (CDN url, 로컬 사본 경로)
    missing_libs: list = field(default_factory=list)  # 같은 버전 사본이 없어 막은 CDN url 과 설명

    def summary(self) -> str:
        all_console = len([c for c in self.console if c[0] == "error"])
        real_console = len([e for e in self.errors if e.startswith("console:")])
        lines = [
            "콘솔 오류 %d건(일부러 막은 요청 때문인 %d건 제외), pageerror %d건, 실패한 요청 %d건, 차단 %d건, 대체 %d건"
            % (real_console, all_console - real_console, len(self.page_errors), len(self.failed_requests), len(self.blocked), len(self.replaced))
        ]
        for e in self.errors:
            lines.append("  오류: %s" % e)
        for u, why in self.failed_requests:
            lines.append("  요청 실패: %s (%s)" % (u, why))
        for u, local in self.replaced:
            lines.append("  대체: %s -> %s" % (u, local))
        return "\n".join(lines)


def file_url(path: str) -> str:
    return "file://" + os.path.abspath(path)


@contextlib.contextmanager
def browser_session(headless: bool = True, slow_mo: int = 0):
    """Chrome(--no-sandbox)을 띄우고 끝나면 닫는다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME,
            headless=headless,
            slow_mo=slow_mo,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--font-render-hinting=none"],
        )
        try:
            yield browser
        finally:
            browser.close()


def install_routes(context, log: PageLog, block_external: bool = True):
    """CDN 대체, 글꼴 차단, 외부 요청 차단 규칙을 context 에 건다."""

    def handler(route):
        url = route.request.url
        host = urlparse(url).hostname or ""
        if host in FONT_HOSTS:
            log.blocked.append(url)
            return route.abort()
        if host == "cdnjs.cloudflare.com" or host.endswith("jsdelivr.net") or host == "unpkg.com":
            local, desc = local_lib_for(url)
            if local:
                log.replaced.append((url, local))
                ctype = "text/css; charset=utf-8" if local.endswith(".css") else "application/javascript; charset=utf-8"
                with open(local, "rb") as f:
                    return route.fulfill(status=200, body=f.read(), headers={"content-type": ctype, "access-control-allow-origin": "*"})
            msg = desc or "CDN 주소에서 라이브러리 이름과 버전을 읽지 못했습니다"
            log.missing_libs.append((url, msg))
            log.errors.append("로컬 사본 없음: %s (%s)" % (msg, url))
            sys.stderr.write("[pw_helpers 오류] 로컬 사본 없음: %s\n  요청: %s\n" % (msg, url))
            log.blocked.append(url)
            return route.abort()
        if url.startswith(("file:", "data:", "blob:", "about:")) or host in LOCAL_HOSTS:
            return route.continue_()
        if block_external:
            log.blocked.append(url)
            return route.abort()
        return route.continue_()

    context.route("**/*", handler)


def attach_listeners(page, log: PageLog):
    def on_console(msg):
        loc = msg.location or {}
        where = "%s:%s" % (loc.get("url", ""), loc.get("lineNumber", ""))
        log.console.append((msg.type, msg.text, where))
        if msg.type == "error":
            # 일부러 막은 글꼴 요청 때문에 생기는 콘솔 오류는 빼고 센다
            if "net::ERR_FAILED" in msg.text and any(h in where or h in msg.text for h in FONT_HOSTS):
                return
            if re.search(r"Failed to load resource: net::ERR_(FAILED|BLOCKED_BY_CLIENT)", msg.text) and _is_blocked(where, log):
                return
            log.errors.append("console: %s (%s)" % (msg.text, where))

    def on_pageerror(err):
        log.page_errors.append(str(err))
        log.errors.append("pageerror: %s" % err)

    def on_failed(req):
        if req.url in log.blocked:
            return
        log.failed_requests.append((req.url, req.failure or ""))

    def on_response(resp):
        if resp.status >= 400:
            log.failed_requests.append((resp.url, "HTTP %d" % resp.status))

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("requestfailed", on_failed)
    page.on("response", on_response)


def _is_blocked(where: str, log: PageLog) -> bool:
    return any(where.startswith(u) for u in log.blocked) or not where.strip(":")


def open_page(
    browser,
    url: str,
    width: int | str = 1280,
    height: int = 800,
    *,
    block_external: bool = True,
    fail_on_missing_lib: bool = True,
    reduced_motion: bool = True,
    wait_until: str = "networkidle",
    extra_wait_ms: int = 300,
    device_scale_factor: float = 1,
    locale: str = "ko-KR",
):
    """새 context 와 page 를 만들어 url 을 연다. (page, PageLog) 를 돌려준다.

    width 에 "mobile", "desktop" 같은 이름을 줘도 된다 (VIEWPORTS 참고).
    다 쓴 뒤 page.context.close() 로 닫는다.
    페이지가 부른 CDN 라이브러리의 같은 버전 사본이 없으면 LocalLibraryMissing 을 낸다
    (fail_on_missing_lib=False 면 예외 없이 log.errors 와 log.missing_libs 에만 남김).
    """
    if isinstance(width, str):
        width, height = VIEWPORTS[width]
    log = PageLog()
    context = browser.new_context(
        viewport={"width": int(width), "height": int(height)},
        device_scale_factor=device_scale_factor,
        locale=locale,
        reduced_motion="reduce" if reduced_motion else "no-preference",
        color_scheme="light",
        is_mobile=int(width) < 600,
        has_touch=int(width) < 600,
    )
    install_routes(context, log, block_external=block_external)
    page = context.new_page()
    attach_listeners(page, log)
    page.goto(url, wait_until=wait_until)
    if extra_wait_ms:
        page.wait_for_timeout(extra_wait_ms)
    if log.missing_libs and fail_on_missing_lib:
        context.close()
        raise LocalLibraryMissing("; ".join(m for _, m in log.missing_libs))
    return page, log


def goto_hash(page, hash_name: str, wait_ms: int = 300):
    """같은 페이지에서 주소의 #이름만 바꾼다 (예: goto_hash(page, "post-supervision-individual"))."""
    page.evaluate("h => { location.hash = h; }", "#" + hash_name.lstrip("#"))
    page.wait_for_timeout(wait_ms)


def full_screenshot(page, path: str, *, full_page: bool = True, hide_caret: bool = True):
    """전체 페이지 스크린샷을 저장하고 경로를 돌려준다."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    page.screenshot(path=path, full_page=full_page, caret="hide" if hide_caret else "initial", animations="disabled")
    return path


def screenshot_url(url: str, path: str, width: int | str = 1280, height: int = 800, **kw):
    """한 번에: 브라우저를 띄워 url 을 열고 전체 스크린샷을 저장. PageLog 를 돌려준다."""
    with browser_session() as browser:
        page, log = open_page(browser, url, width, height, **kw)
        full_screenshot(page, path)
        page.context.close()
        return log


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="페이지를 열어 전체 스크린샷과 콘솔 기록을 남긴다")
    ap.add_argument("url")
    ap.add_argument("out", help="스크린샷 파일 경로 (.png)")
    ap.add_argument("--width", default="1280", help="너비(px) 또는 desktop, mobile 등")
    ap.add_argument("--height", type=int, default=800)
    ap.add_argument("--allow-external", action="store_true", help="외부 요청을 막지 않음")
    a = ap.parse_args(argv)
    w = int(a.width) if a.width.isdigit() else a.width
    try:
        log = screenshot_url(a.url, a.out, w, a.height, block_external=not a.allow_external)
    except LocalLibraryMissing as e:
        print("[오류] %s" % e)
        return 1
    print("저장: %s" % a.out)
    print(log.summary())
    return 1 if log.errors else 0


if __name__ == "__main__":
    sys.exit(main())
