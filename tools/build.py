#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GitHub Pages 재현 빌드 (개발 C)

GitHub Pages 의 기본 빌드(Jekyll 3.10.0, Liquid 4.0.4, kramdown 2.4 + GFM 파서)
가운데 이 사이트에 필요한 부분만 파이썬으로 흉내 낸다. 실제 Jekyll 을 대신하지
않는다. 최종 확인은 배포 후 GitHub 빌드 결과로 한다.

사용법
  python3 tools/build.py                      # 기본: src=저장소(tools 의 부모), dest=저장소 옆 build/_site
  python3 tools/build.py --unpublished        # published: false 글도 포함 (미리보기용)
  python3 tools/build.py --src DIR --dest DIR
  python3 tools/build.py --time 2026-12-01T09:00:00+09:00   # site.time 고정 (재현 가능한 결과)
  python3 tools/build.py --report-json out.json              # 오류와 경고를 JSON 으로도 저장

종료 코드: 오류가 하나라도 있으면 1, 아니면 0. 경고는 출력만 한다.
실제 GitHub 빌드라면 실패했을 오류(날짜 해석 불가, Liquid 구문 오류 등)가 있으면 출력 폴더를 비우고
BUILD-FAILED.txt 만 남긴다 (실제 GitHub Pages 는 직전 배포를 계속 보여 주므로). --keep-on-fatal 로 끌 수 있다.

기본 경로 (환경 변수로 바꿀 수 있음)
  SITE_SRC        사이트 소스. 없으면 이 파일이 있는 tools 폴더의 부모(저장소)
  SITE_BUILD_DIR  빌드 출력. 없으면 저장소와 같은 위치의 build/_site (저장소 밖)

Jekyll 3.10 원본 코드에서 확인해 그대로 따른 동작 (지시서 설명과 다른 부분 포함):
  * output: false 컬렉션의 글은 빌드 중에 먼저 렌더링되어, posts.json 같은 페이지에서
    doc.content 를 읽으면 이미 HTML 로 바뀐 본문이 나온다 (site.rb render_docs 후 render_pages).
  * front matter 에 date 가 없고 파일 이름에도 날짜가 없으면 doc.date 는 비어 있다(nil).
    빌드 시각은 Document#date 메서드를 부를 때만 채워지는데, future: true 와 output: false
    조합에서는 아무도 부르지 않는다.
  * 파일 이름 날짜(YYYY-MM-DD-이름.md)는 front matter 에 date 가 없을 때만 쓴다.
  * title 이 없으면(nil) Jekyll 은 파일 이름으로 제목을 만든다 ("foo-bar" -> "Foo Bar").
    --no-auto-title 을 주면 비워 둔다.
  * future 설정은 output: false 컬렉션의 목록(site.<이름>)에 영향을 주지 않는다.
  * front matter YAML 이 깨진 글은 실제 Jekyll 에서 오류를 출력하고도 빈 데이터로
    컬렉션에 남는다(published: false 도 읽히지 않으므로 숨겨지지 않음). 여기서도 똑같이
    남기되 오류로 보고한다.
  * date 값이 날짜로 해석되지 않으면 실제 Jekyll 은 빌드 전체가 실패한다(InvalidDateError).
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import functools
import html
import json
import os
import random
import re
import shutil
import sys
import urllib.parse
from html.entities import name2codepoint
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import yaml
    from liquid import Environment, LaxLegacyParser
    from liquid._strftime import ruby_strftime as _liquid_ruby_strftime
    from markdown_it import MarkdownIt
    from markdown_it.common.utils import escapeHtml, unescapeAll
    from markdown_it.rules_block import hr as _mdit_hr
    from markdown_it.rules_block import table as _mdit_table
    from mdit_py_plugins.footnote import footnote_plugin
    from mdit_py_plugins.tasklists import tasklists_plugin
except ImportError as _e:  # pragma: no cover
    sys.stderr.write(
        "필요한 파이썬 패키지가 없습니다: %s\n"
        "설치: pip install --break-system-packages python-liquid markdown-it-py mdit-py-plugins pyyaml\n" % _e
    )
    sys.exit(2)

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TOOLS_DIR)
WORK_DIR = os.path.dirname(REPO_DIR)  # 저장소를 담은 폴더. 빌드와 미리보기 출력은 저장소 밖 이곳 아래에 둔다
DEFAULT_SRC = os.environ.get("SITE_SRC") or REPO_DIR
DEFAULT_DEST = os.environ.get("SITE_BUILD_DIR") or os.path.join(WORK_DIR, "build", "_site")

JEKYLL_VERSION = "3.10.0"

# --------------------------------------------------------------------------
# 보고
# --------------------------------------------------------------------------


def safe_text(s: str) -> str:
    """화면 출력용: 사용자 글에 든 가운데점, 긴 줄표를 코드 표기로 바꿔 도구 메시지에 그 글자가 나오지 않게 한다."""
    return str(s).replace("\u00b7", "<U+00B7>").replace("\u2014", "<U+2014>")


class Reporter:
    """오류(error), 경고(warning), 참고(info) 메시지를 모은다."""

    LABEL = {"error": "오류", "warning": "경고", "info": "참고"}

    def __init__(self, quiet: bool = False):
        self.items: list[dict] = []
        self.quiet = quiet

    def add(self, level: str, path: str | None, message: str, line: int | None = None):
        self.items.append({"level": level, "path": path, "line": line, "message": message})

    def error(self, path, message, line=None):
        self.add("error", path, message, line)

    def warn(self, path, message, line=None):
        self.add("warning", path, message, line)

    def info(self, path, message, line=None):
        self.add("info", path, message, line)

    @property
    def errors(self):
        return [i for i in self.items if i["level"] == "error"]

    @property
    def warnings(self):
        return [i for i in self.items if i["level"] == "warning"]

    def format_item(self, it: dict) -> str:
        loc = it["path"] or "(전체)"
        if it["line"]:
            loc += ":%d" % it["line"]
        return "[%s] %s: %s" % (self.LABEL[it["level"]], loc, it["message"])

    def print_all(self, stream=sys.stdout):
        order = {"error": 0, "warning": 1, "info": 2}
        for it in sorted(self.items, key=lambda i: order[i["level"]]):
            if self.quiet and it["level"] == "info":
                continue
            print(safe_text(self.format_item(it)), file=stream)


# --------------------------------------------------------------------------
# Ruby 흉내: 시간, 문자열, 비교, JSON
# --------------------------------------------------------------------------


class RTime(dt.datetime):
    """Ruby Time 처럼 문자열로 바뀌는 datetime ("2027-01-05 00:00:00 +0900")."""

    def __str__(self):  # Ruby Time#to_s
        return self.strftime("%Y-%m-%d %H:%M:%S %z")

    @classmethod
    def of(cls, d: dt.datetime) -> "RTime":
        return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, tzinfo=d.tzinfo)


_DATE_RE = re.compile(
    r"""^\s*(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})\.?
        (?:(?:\s+|T)(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?
        \s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?\s*$""",
    re.X | re.I,
)
_COMPACT_DATE_RE = re.compile(r"^\s*(\d{4})(\d{2})(\d{2})\s*$")


def ruby_time_parse(s: str, tz) -> RTime:
    """Ruby Time.parse 의 흔한 경우만 흉내 낸다. 해석 못 하면 ValueError.

    실제 Ruby 는 "Jan 5 2027" 같은 형식도 받지만 여기서는 받지 않는다(보수적으로 오류).
    """
    m = _DATE_RE.match(s)
    if m:
        y, mo, d, hh, mm, ss, frac, zone = m.groups()
        tzinfo = tz
        if zone:
            z = zone.upper()
            if z in ("Z", "UTC", "GMT"):
                tzinfo = dt.timezone.utc
            else:
                sign = 1 if z[0] == "+" else -1
                digits = z[1:].replace(":", "")
                tzinfo = dt.timezone(sign * dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
        us = int((frac or "0")[:6].ljust(6, "0"))
        val = _ruby_local(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), us, tzinfo)
        return RTime.of(val.astimezone(tz))
    m = _COMPACT_DATE_RE.match(s)
    if m:
        return RTime.of(_ruby_local(int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, 0, 0, 0, tz))
    raise ValueError("no time information in %r" % s)


def _ruby_local(y, mo, d, hh, mm, ss, us, tzinfo) -> dt.datetime:
    """Ruby Time.local 흉내: 월은 1~12, 일은 1~31 만 받고, 그 달에 없는 일(2월 30일)은 다음 달로 넘긴다."""
    if not (1 <= mo <= 12 and 1 <= d <= 31 and 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 60):
        raise ValueError("argument out of range")
    base = dt.datetime(y, mo, 1, hh, mm, min(ss, 59), us, tzinfo=tzinfo)
    return base + dt.timedelta(days=d - 1)


def is_calendar_date(y, mo, d) -> bool:
    try:
        dt.date(y, mo, d)
        return True
    except ValueError:
        return False


def to_rtime(value, tz) -> RTime:
    """Jekyll Utils.parse_date(value.to_s) 흉내. 실패하면 ValueError."""
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:  # YAML 의 시간대 없는 timestamp 는 UTC 로 해석됨
            value = value.replace(tzinfo=dt.timezone.utc)
        return RTime.of(value.astimezone(tz))
    if isinstance(value, dt.date):
        return RTime.of(dt.datetime(value.year, value.month, value.day, tzinfo=tz))
    return ruby_time_parse(rstr(value), tz)


def rstr(v) -> str:
    """Ruby 의 to_s 흉내."""
    if v is None or _is_undefined(v):
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, str):
        return v
    if isinstance(v, RTime):
        return str(v)
    if isinstance(v, dt.datetime):
        return str(RTime.of(v))
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(rinspect(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join("%s=>%s" % (rinspect(k), rinspect(x)) for k, x in v.items()) + "}"
    return str(v)


def rinspect(v) -> str:
    if v is None or _is_undefined(v):
        return "nil"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    return rstr(v)


def _is_undefined(v) -> bool:
    return type(v).__name__ in ("Undefined", "StrictUndefined", "FalsyStrictUndefined") or (
        hasattr(v, "__liquid__") and type(v).__module__.startswith("liquid") and "ndefined" in type(v).__name__
    )


def nil(v) -> bool:
    return v is None or _is_undefined(v)


def rcmp(a, b):
    """Ruby <=> 흉내. 비교할 수 없으면 None."""
    num = (int, float)
    if isinstance(a, bool) or isinstance(b, bool):
        if a is b:
            return 0
        return None
    if isinstance(a, num) and isinstance(b, num):
        return (a > b) - (a < b)
    if isinstance(a, str) and isinstance(b, str):
        ab, bb = a.encode("utf-8"), b.encode("utf-8")
        return (ab > bb) - (ab < bb)
    if isinstance(a, dt.datetime) and isinstance(b, dt.datetime):
        try:
            return (a > b) - (a < b)
        except TypeError:
            return None
    if isinstance(a, dt.date) and isinstance(b, dt.date) and not isinstance(a, dt.datetime) and not isinstance(b, dt.datetime):
        return (a > b) - (a < b)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        for x, y in zip(a, b):
            c = rcmp(x, y)
            if c is None or c != 0:
                return c
        return (len(a) > len(b)) - (len(a) < len(b))
    if a is None and b is None:
        return 0
    return None


def ruby_json(o) -> str:
    """Jekyll jsonify (Ruby JSON.generate) 흉내. 한글은 그대로, 공백 없이."""
    if nil(o):
        return "null"
    if o is True:
        return "true"
    if o is False:
        return "false"
    if isinstance(o, int):
        return str(o)
    if isinstance(o, float):
        return repr(o)
    if isinstance(o, str):
        return json.dumps(o, ensure_ascii=False)
    if isinstance(o, (dt.date, dt.datetime)):
        return json.dumps(rstr(o), ensure_ascii=False)
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(rstr(k), ensure_ascii=False) + ":" + ruby_json(v) for k, v in o.items()) + "}"
    if isinstance(o, (list, tuple)):
        return "[" + ",".join(ruby_json(v) for v in o) + "]"
    return json.dumps(rstr(o), ensure_ascii=False)


def ruby_strftime(d, fmt: str) -> str:
    if isinstance(d, dt.date) and not isinstance(d, dt.datetime):
        d = dt.datetime(d.year, d.month, d.day)
    fmt = re.sub(r"%(\d*)L", lambda m: "%03d" % (d.microsecond // 1000), fmt)
    fmt = re.sub(r"%(\d*)N", lambda m: ("%06d" % d.microsecond + "000")[: int(m.group(1) or 9)], fmt)
    return _liquid_ruby_strftime(d, fmt)


# --------------------------------------------------------------------------
# YAML (SafeYAML 흉내: PyYAML safe_load, YAML 1.1)
# --------------------------------------------------------------------------


class PsychLikeLoader(yaml.SafeLoader):
    """PyYAML SafeLoader 에서 Ruby Psych 와 다른 점 하나를 맞춘 로더.

    Psych 는 2027-13-45, 2027-02-30 처럼 날짜 모양이지만 달력에 없는 값을 오류 없이 글자로 남긴다.
    (그 뒤 Jekyll 이 Time.parse 로 읽어 2027-02-30 은 2027-03-02 가 되고, 2027-13-45 는 빌드 실패)
    """

    def construct_yaml_timestamp(self, node):
        try:
            return super().construct_yaml_timestamp(node)
        except (ValueError, OverflowError):
            return self.construct_scalar(node)


PsychLikeLoader.add_constructor("tag:yaml.org,2002:timestamp", PsychLikeLoader.construct_yaml_timestamp)


def yaml_load(text: str):
    """(data, error_message, line) 를 돌려준다. line 은 text 기준 1부터. 오류 메시지는 한국어 설명과 고치는 방법."""
    try:
        return yaml.load(text, Loader=PsychLikeLoader), None, None
    except yaml.YAMLError as e:
        msg, line, fix = yaml_error_info(e, text)
        return None, msg + ((" 고치는 방법: " + fix) if fix else ""), line
    except Exception as e:
        return None, "글 정보를 해석하지 못했습니다 (%s)" % e, None


_YAML_PROBLEM_KO = [
    ("mapping values are not allowed", "값 안의 콜론(:) 때문에 '이름: 값' 이 한 줄에 두 번 있는 것처럼 읽혔습니다"),
    ("found character '\\t'", "탭 문자가 있습니다"),
    ("could not find expected ':'", "'이름: 값' 형식이 아닌 줄이 있습니다"),
    ("did not find expected key", "'이름: 값' 형식이 맞지 않는 줄이 있습니다"),
    ("expected <block end>, but found", "값의 앞부분만 한 덩어리로 읽히고 뒤에 글자가 남았습니다"),
    ("found unexpected end of stream", "따옴표나 괄호가 닫히지 않았습니다"),
    ("found undefined alias", "값이 * 로 시작합니다"),
    ("found character that cannot start any token", "값의 첫 글자로 쓸 수 없는 기호가 있습니다"),
    ("expected ',' or ']'", "대괄호([ ])가 목록 표시로 읽혔습니다"),
    ("expected ',' or '}'", "중괄호({ })가 묶음 표시로 읽혔습니다"),
    ("found unknown escape character", "큰따옴표 안의 역슬래시(\\) 뒤 글자를 해석할 수 없습니다"),
]


def yaml_line_diagnosis(line: str):
    """한 줄(이름: 값)을 보고 흔한 원인과 고치는 방법을 돌려준다. 모르면 None."""
    if "\t" in line:
        return "탭 문자가 있습니다", "탭 대신 공백을 쓰세요."
    m = re.match(r"^\s*([A-Za-z_][\w-]*)\s*:(?:\s+(.*))?$", line)
    if not m:
        if line.strip() and ":" not in line and not line.strip().startswith("#"):
            return "'이름: 값' 형식이 아닌 줄입니다", "이 줄을 지우거나 '이름: 값' 형식으로 쓰세요."
        return None
    key, val = m.group(1), (m.group(2) or "").strip()
    if not val:
        return None
    first = val[0]
    reason = None
    if first in "[{":
        reason = "값이 %s 로 시작하면 목록이나 묶음 표시로 읽힙니다" % first
    elif first in "*&!%@`|>":
        reason = "값이 %s 로 시작하면 특수 기호로 읽힙니다" % first
    elif first in "\"'":
        close = val.find(first, 1)
        if close == -1:
            reason = "따옴표가 닫히지 않았습니다"
        else:
            rest = val[close + 1:].strip()
            if rest and not rest.startswith("#"):
                reason = "따옴표가 값 중간에서 닫혀 뒤에 글자가 남았습니다"
    elif re.search(r":(\s|$)", val):
        reason = "값 안에 콜론(:)과 공백이 있습니다"
    if not reason:
        return None
    inner = val
    if first in "\"'" and inner.endswith(first) and len(inner) > 1:
        inner = inner[1:-1]
    elif first in "\"'":
        inner = inner[1:]
    inner = inner.replace('"', "'")
    return reason, '%s: "%s" 처럼 값 전체를 큰따옴표로 감싸세요 (안의 큰따옴표는 작은따옴표로).' % (key, inner)


def yaml_error_info(e, text: str):
    """(한국어 메시지, 줄 번호, 고치는 방법) 을 돌려준다. 줄 번호는 text 기준 1부터."""
    prob = (getattr(e, "problem", None) or str(e)).strip()
    ctx = (getattr(e, "context", None) or "").strip()
    pmark = getattr(e, "problem_mark", None)
    cmark = getattr(e, "context_mark", None)
    lines = text.split("\n")
    cands = []
    for mk in (pmark, cmark):
        if mk is not None:
            cands.extend([mk.line, mk.line - 1])
    reason, fix, line = None, None, None
    for ln in cands:
        if 0 <= ln < len(lines):
            d = yaml_line_diagnosis(lines[ln])
            if d:
                reason, fix = d
                line = ln + 1
                break
    if reason is None:
        for key, ko in _YAML_PROBLEM_KO:
            if key in prob or key in ctx:
                reason = ko
                break
    if line is None:
        mk = pmark or cmark
        line = mk.line + 1 if mk is not None else None
    if reason is None:
        reason = "글 정보의 형식이 맞지 않습니다"
    if fix is None and ("quoted scalar" in ctx or "end of stream" in prob):
        fix = "여는 따옴표와 닫는 따옴표가 짝이 맞는지 확인하세요."
    msg = "글 정보(YAML) 오류: %s. (원문: %s)" % (reason, prob)
    return msg, line, fix


def describe_yaml_error(e, text: str = "") -> str:
    msg, _line, fix = yaml_error_info(e, text)
    return msg + ((" 고치는 방법: " + fix) if fix else "")


YAML_FRONT_MATTER_RE = re.compile(r"\A(---\s*\n.*?\n?)^((---|\.\.\.)\s*$\n?)", re.S | re.M)
YAML_HEADER_RE = re.compile(rb"\A---\s*\r?\n")


def has_yaml_header(path: str) -> bool:
    """Jekyll Utils.has_yaml_header? : 첫 줄이 '---' 인가 (BOM 이 있으면 아님)."""
    try:
        with open(path, "rb") as f:
            first = f.readline()
    except OSError:
        return False
    return bool(YAML_HEADER_RE.match(first))


# --------------------------------------------------------------------------
# kramdown (GFM 입력) 흉내: markdown-it-py
# --------------------------------------------------------------------------

_KD_SYMS_DEFAULT = {
    "mdash": "\u2014",
    "ndash": "\u2013",
    "hellip": "\u2026",
    "laquo": "\u00ab",
    "raquo": "\u00bb",
    "laquo_space": "\u00ab\u00a0",
    "raquo_space": "\u00a0\u00bb",
}
_KD_SYM_TOKENS = {"---": "mdash", "--": "ndash", "...": "hellip", "<< ": "laquo_space", " >>": "raquo_space", "<<": "laquo", ">>": "raquo"}
_KD_SYM_RE = re.compile(r"---|--|\.\.\.|<< | >>|<<|>>")
_NON_WORD_RE = re.compile(r"[^\w\- \t]")
_PRE_RE = re.compile(r"<pre\b[^>]*>(?:(?!^[ \t]*(?:```|~~~)).)*?</pre>", re.S | re.M | re.I)
_PH = "\ue000"


class Kramdown:
    """GitHub Pages 의 kramdown 설정(input GFM, hard_wrap false, auto_ids, rouge)을 흉내 낸 변환기."""

    def __init__(self, kopts: dict | None = None):
        kopts = dict(kopts or {})
        self.auto_ids = kopts.get("auto_ids", True) not in (False, "false")
        self.hard_wrap = kopts.get("hard_wrap", False) in (True, "true")
        default_lang = ((kopts.get("syntax_highlighter_opts") or {}).get("default_lang")) or "plaintext"
        self.default_lang = str(default_lang)
        syms = dict(_KD_SYMS_DEFAULT)
        for k, v in (kopts.get("typographic_symbols") or {}).items():
            if str(k) in syms:
                syms[str(k)] = rstr(v)
        self.syms = syms
        sq = kopts.get("smart_quotes", "lsquo,rsquo,ldquo,rdquo")
        names = [x.strip() for x in (sq.split(",") if isinstance(sq, str) else list(sq))]
        chars = []
        for n in names[:4]:
            if n == "apos":
                chars.append("'")
            elif n in name2codepoint:
                chars.append(chr(name2codepoint[n]))
            elif re.fullmatch(r"#\d+", n):
                chars.append(chr(int(n[1:])))
            else:
                chars.append(n)
        while len(chars) < 4:
            chars.append('"')
        # kramdown 순서: lsquo, rsquo, ldquo, rdquo / markdown-it 순서: “ ” ‘ ’
        quotes = [chars[2], chars[3], chars[0], chars[1]]

        md = MarkdownIt(
            "commonmark",
            {"html": True, "typographer": True, "xhtmlOut": True, "breaks": self.hard_wrap, "linkify": False},
        )
        md.enable(["table", "strikethrough", "smartquotes"])
        md.options["quotes"] = quotes
        md.use(footnote_plugin)
        md.use(tasklists_plugin)
        md.core.ruler.before("smartquotes", "kd_typo", self._typo_rule)
        md.core.ruler.push("kd_ids", self._ids_rule)
        md.core.ruler.push("kd_del", self._del_rule)
        md.core.ruler.push("kd_ol", self._ol_rule)
        # kramdown GFM(paragraph_end)에서는 표와 가로줄(***)이 바로 앞 문단을 끊지 못한다.
        md.block.ruler.at("table", _mdit_table, {"alt": ["reference"]})
        md.block.ruler.at("hr", _mdit_hr, {"alt": ["reference", "blockquote", "list"]})
        md.add_render_rule("code_inline", self._render_code_inline)
        kd = self

        def _fence(self_r, tokens, idx, options, env):
            return kd._render_fence(tokens, idx)

        def _code_block(self_r, tokens, idx, options, env):
            return kd._render_code_block(tokens, idx)

        md.add_render_rule("fence", _fence)
        md.add_render_rule("code_block", _code_block)
        self.md = md

    # --- core rules
    def _typo_rule(self, state):
        for blk in state.tokens:
            if blk.type != "inline" or not blk.children:
                continue
            for ch in blk.children:
                if ch.type == "text" and _KD_SYM_RE.search(ch.content):
                    ch.content = _KD_SYM_RE.sub(lambda m: self.syms[_KD_SYM_TOKENS[m.group(0)]], ch.content)

    def _ids_rule(self, state):
        if not self.auto_ids:
            return
        counter = state.env.setdefault("_kd_id_counter", {})
        toks = state.tokens
        for i, t in enumerate(toks):
            if t.type == "heading_open" and not t.attrGet("id"):
                raw = toks[i + 1].content if i + 1 < len(toks) and toks[i + 1].type == "inline" else ""
                r = _NON_WORD_RE.sub("", raw.lower()).replace(" ", "-").replace("\t", "-")
                n = counter.get(r, -1) + 1
                counter[r] = n
                t.attrSet("id", r + ("-%d" % n if n > 0 else ""))

    @staticmethod
    def _del_rule(state):
        for blk in state.tokens:
            if blk.type == "inline" and blk.children:
                for ch in blk.children:
                    if ch.type in ("s_open", "s_close"):
                        ch.tag = "del"

    @staticmethod
    def _ol_rule(state):
        # kramdown 의 HTML 출력은 번호 목록의 시작 번호를 쓰지 않는다 (항상 1부터).
        for t in state.tokens:
            if t.type == "ordered_list_open" and t.attrs and "start" in t.attrs:
                del t.attrs["start"]

    # --- renderers
    @staticmethod
    def _render_code_inline(self_r, tokens, idx, options, env):
        return '<code class="language-plaintext highlighter-rouge">%s</code>' % escapeHtml(tokens[idx].content)

    def _wrap_code(self, lang, content):
        return (
            '<div class="language-%s highlighter-rouge"><div class="highlight"><pre class="highlight"><code>%s</code></pre></div></div>\n'
            % (escapeHtml(lang), escapeHtml(content))
        )

    def _render_fence(self, tokens, idx):
        info = unescapeAll(tokens[idx].info or "").strip()
        lang = info.split()[0] if info else self.default_lang
        return self._wrap_code(lang, tokens[idx].content)

    def _render_code_block(self, tokens, idx):
        return self._wrap_code(self.default_lang, tokens[idx].content)

    @staticmethod
    def preprocess(text: str) -> str:
        """kramdown 과 CommonMark 의 목록 규칙 차이를 맞춘다 (코드 블록 밖에서만).

        * "1) 항목" 은 kramdown 에서 목록이 아니다 -> 글자 그대로 둔다.
        * kramdown(GFM, paragraph_end)은 "2027. ..." 처럼 1 이 아닌 번호로도 앞 문단을 끊고 목록을 시작한다.
        """
        out = []
        fence = None
        in_list = False
        prev_nonblank = False
        for line in text.split("\n"):
            fm = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if fence:
                out.append(line)
                if fm and fm.group(1)[0] == fence[0] and len(fm.group(1)) >= len(fence) and not line.strip()[len(fm.group(1)):].strip():
                    fence = None
                continue
            if fm:
                fence = fm.group(1)
                out.append(line)
                prev_nonblank = True
                continue
            if not line.strip():
                in_list = False
                prev_nonblank = False
                out.append(line)
                continue
            line = re.sub(r"^( {0,3}\d+)\)(?=[ \t])", r"\1\\)", line)
            is_ol = re.match(r"^ {0,3}\d+\.[ \t]", line) is not None
            is_ul = re.match(r"^ {0,3}[*+-][ \t]", line) is not None
            if is_ol and prev_nonblank and not in_list:
                out.append("")
            if is_ol or is_ul:
                in_list = True
            out.append(line)
            prev_nonblank = True
        return "\n".join(out)

    def convert(self, text: str) -> str:
        # kramdown 은 블록 HTML 을 닫는 태그까지 통째로 다루지만 markdown-it 은 빈 줄에서 끊는다.
        # 이미 HTML 로 바뀐 본문을 다시 markdownify 할 때 코드 블록이 깨지지 않도록 <pre> 안의 줄바꿈을 보호한다.
        src = _PRE_RE.sub(lambda m: m.group(0).replace("\n", _PH), self.preprocess(text or ""))
        out = self.md.render(src)
        return out.replace(_PH, "\n")


# --------------------------------------------------------------------------
# 설정
# --------------------------------------------------------------------------

JEKYLL_DEFAULT_EXCLUDE = ["Gemfile", "Gemfile.lock", "node_modules", "vendor/bundle/", "vendor/cache/", "vendor/gems/", "vendor/ruby/"]
MARKDOWN_EXT_DEFAULT = "markdown,mkdown,mkdn,mkd,md"


def deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        if v is None and k in out:
            continue
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(src: str, rep: Reporter) -> dict:
    cfg_path = os.path.join(src, "_config.yml")
    user: dict = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            rep.error("_config.yml", "UTF-8 이 아닌 파일입니다. 실제 GitHub 빌드가 실패합니다.")
            text = raw.decode("utf-8", "replace")
        data, err, line = yaml_load(text)
        if err:
            rep.error("_config.yml", err + " (실제 GitHub 빌드가 실패합니다)", line)
        elif data is None:
            user = {}
        elif not isinstance(data, dict):
            rep.error("_config.yml", "설정 파일의 최상위가 '이름: 값' 목록이 아닙니다.")
        else:
            user = data
    else:
        rep.info("_config.yml", "설정 파일이 없습니다. GitHub Pages 기본값으로 빌드합니다.")

    defaults = {
        "source": src,
        "collections_dir": "",
        "include": [".htaccess"],
        "exclude": list(JEKYLL_DEFAULT_EXCLUDE),
        "markdown_ext": MARKDOWN_EXT_DEFAULT,
        "excerpt_separator": "\n\n",
        "timezone": None,
        "future": True,  # GitHub Pages 기본값 (Jekyll 자체 기본값은 false)
        "unpublished": False,
        "baseurl": "",
        "url": "",
        "theme": "jekyll-theme-primer",
        "markdown": "kramdown",
        "kramdown": {
            "input": "GFM",
            "hard_wrap": False,
            "gfm_quirks": "paragraph_end",
            "auto_ids": True,
            "syntax_highlighter_opts": {"default_lang": "plaintext"},
        },
        "collections": {},
    }
    if "exclude" not in user:
        defaults["exclude"] = JEKYLL_DEFAULT_EXCLUDE + ["CNAME"]
    cfg = deep_merge(defaults, user)
    if "theme" in user:
        cfg["theme"] = user["theme"]
    for opt in ("include", "exclude"):
        if isinstance(cfg.get(opt), str):
            cfg[opt] = [x.strip() for x in cfg[opt].split(",") if x.strip()]
        elif cfg.get(opt) is None:
            cfg[opt] = []
    # collections: 배열이면 output false 로
    cols = cfg.get("collections")
    if isinstance(cols, list):
        cols = {str(c): {} for c in cols}
    elif not isinstance(cols, dict):
        cols = {}
    norm = {}
    for label, meta in cols.items():
        norm[str(label)] = meta if isinstance(meta, dict) else {}
    cfg["collections"] = norm
    md = str(cfg.get("markdown", "kramdown")).lower()
    if md not in ("kramdown", "gfm", "commonmarkghpages"):
        cfg["markdown"] = "kramdown"
    elif md != "kramdown":
        rep.warn("_config.yml", "markdown: %s 설정은 재현하지 않습니다. kramdown 으로 빌드합니다." % cfg.get("markdown"))
    if cfg.get("defaults"):
        rep.warn("_config.yml", "defaults(front matter 기본값)는 재현 빌드가 적용하지 않습니다.")
    if cfg.get("collections_dir"):
        rep.warn("_config.yml", "collections_dir 는 재현 빌드가 지원하지 않습니다.")
    if user.get("plugins") or user.get("gems"):
        rep.info("_config.yml", "plugins 설정은 재현 빌드가 무시합니다 (GitHub Pages 허용 목록 플러그인만 실제로 동작).")
    if "theme" not in user:
        rep.info(
            "_config.yml",
            "theme 를 지정하지 않으면 GitHub Pages 는 기본 테마(jekyll-theme-primer)를 쓰고 assets/css/style.css 를 추가로 만듭니다. "
            "재현 빌드는 이 파일을 만들지 않습니다. 필요 없으면 _config.yml 에 'theme: null' 을 넣으면 됩니다.",
        )
    return cfg


def resolve_tz(cfg: dict, rep: Reporter):
    tzname = cfg.get("timezone")
    if not tzname:
        return dt.timezone.utc  # GitHub 빌드 서버는 UTC
    try:
        return ZoneInfo(str(tzname))
    except (ZoneInfoNotFoundError, ValueError):
        rep.warn("_config.yml", "timezone '%s' 를 알 수 없습니다. UTC 로 빌드합니다 (실제 GitHub 도 UTC 로 동작)." % tzname)
        return dt.timezone.utc


# --------------------------------------------------------------------------
# 파일 거르기 (Jekyll EntryFilter)
# --------------------------------------------------------------------------


class EntryFilter:
    SPECIAL = (".", "_", "#", "~")

    def __init__(self, src: str, cfg: dict):
        self.src = src
        self.include = [str(x) for x in cfg.get("include") or []]
        self.exclude = [str(x) for x in cfg.get("exclude") or []]

    @staticmethod
    def _match(patterns, rel):
        # Jekyll 은 fnmatch 와 "앞부분이 같으면" 둘 중 하나라도 맞으면 걸러낸다.
        # 그래서 exclude 에 "posts" 를 쓰면 posts.json 까지 빠진다.
        for exp in patterns:
            e = exp.lstrip("/")
            if not e:
                continue
            if fnmatch.fnmatchcase(rel, e) or rel.startswith(e):
                return e
        return None

    @classmethod
    def _glob_include(cls, patterns, rel):
        return cls._match(patterns, rel) is not None

    def included(self, rel):
        return self._glob_include(self.include, rel) or self._glob_include(self.include, os.path.basename(rel))

    def excluded(self, rel):
        return self._glob_include(self.exclude, rel)

    def special(self, rel):
        return rel[:1] in self.SPECIAL or os.path.basename(rel)[:1] in self.SPECIAL

    def rejects(self, rel) -> str | None:
        full = os.path.join(self.src, rel)
        if os.path.islink(full):
            real = os.path.realpath(full)
            if not (real + os.sep).startswith(os.path.realpath(self.src) + os.sep):
                return "symlink"
        if self.included(rel):
            return None
        if self.special(rel):
            return "special"
        if rel.endswith("~"):
            return "backup"
        if self.excluded(rel):
            return "excluded"
        return None


# --------------------------------------------------------------------------
# 문서(컬렉션 글)와 페이지
# --------------------------------------------------------------------------

DATE_FILENAME_RE = re.compile(r"^(?:.+/)*(\d{2,4}-\d{1,2}-\d{1,2})-(.*)(\.[^.]+)$")
DATELESS_FILENAME_RE = re.compile(r"^(?:.+/)*(.*)(\.[^.]+)$")


def titleize_slug(slug: str) -> str:
    return " ".join(p.capitalize() for p in slug.split("-"))


def has_liquid_construct(s) -> bool:
    return isinstance(s, str) and ("{%" in s or "{{" in s)


def url_escape_path(p: str) -> str:
    return urllib.parse.quote(p, safe="/!$&'()*+,;=:@-._~")


class Site:
    def __init__(self, args, rep: Reporter):
        self.args = args
        self.rep = rep
        self.src = os.path.abspath(args.src)
        self.dest = os.path.abspath(args.dest)
        self.cfg = load_config(self.src, rep)
        if args.unpublished:
            self.cfg["unpublished"] = True
        self.tz = resolve_tz(self.cfg, rep)
        if args.time:
            try:
                self.time = ruby_time_parse(args.time, self.tz)
            except ValueError:
                rep.error(None, "--time 값을 해석하지 못했습니다: %s" % args.time)
                self.time = RTime.of(dt.datetime.now(self.tz))
        else:
            self.time = RTime.of(dt.datetime.now(self.tz).replace(microsecond=0))
        self.filter = EntryFilter(self.src, self.cfg)
        self.md_exts = {"." + e.strip().lower() for e in str(self.cfg.get("markdown_ext", MARKDOWN_EXT_DEFAULT)).split(",") if e.strip()}
        self.kd = Kramdown(self.cfg.get("kramdown") or {})
        self.pages: list[dict] = []
        self.static_files: list[dict] = []
        self.collections: dict[str, dict] = {}
        self.data: dict = {}
        # _config.yml 을 읽지 못하면 실제 GitHub 빌드도 실패한다
        self.fatal = any(i["path"] == "_config.yml" for i in rep.errors)
        self.env = make_liquid_env(self)
        self.env_lax = make_liquid_env(self, lax=True)
        self.docs_excluded: list[tuple[str, str]] = []

    # ---- 경로 도우미
    def rel(self, full: str) -> str:
        return os.path.relpath(full, self.src).replace(os.sep, "/")

    def is_markdown(self, path: str) -> bool:
        return os.path.splitext(path)[1].lower() in self.md_exts

    # ---- 읽기
    def read(self):
        if os.path.exists(os.path.join(self.src, ".nojekyll")):
            self.rep.warn(
                ".nojekyll",
                "이 파일이 있으면 GitHub Pages 가 Jekyll 빌드를 하지 않아 posts.json 같은 Liquid 템플릿이 원문 그대로 배포됩니다. "
                "재현 빌드는 Jekyll 처리를 계속합니다.",
            )
        for d in ("_layouts", "_includes", "_plugins", "_sass"):
            if os.path.isdir(os.path.join(self.src, d)):
                self.rep.warn(d, "이 폴더는 재현 빌드가 처리하지 않습니다.")
        if os.path.isdir(os.path.join(self.src, "_posts")):
            self.rep.warn("_posts", "_posts 폴더(블로그 글)는 재현 빌드가 처리하지 않습니다.")
        self.read_data()
        self.read_directories("")
        self.read_collections()
        self.pages.sort(key=lambda p: p["name"])
        self.static_files.sort(key=lambda s: s["relative_path"])

    def read_data(self):
        ddir = os.path.join(self.src, "_data")
        if not os.path.isdir(ddir):
            return
        for root, _dirs, files in os.walk(ddir):
            for fn in sorted(files):
                full = os.path.join(root, fn)
                key = os.path.splitext(fn)[0]
                ext = os.path.splitext(fn)[1].lower()
                try:
                    with open(full, encoding="utf-8") as f:
                        text = f.read()
                    if ext in (".yml", ".yaml"):
                        val, err, line = yaml_load(text)
                        if err:
                            self.rep.error(self.rel(full), err, line)
                            continue
                    elif ext == ".json":
                        val = json.loads(text)
                    else:
                        continue
                except Exception as e:
                    self.rep.error(self.rel(full), "데이터 파일을 읽지 못했습니다: %s" % e)
                    continue
                self.data[key] = val

    def read_directories(self, reldir: str):
        base = os.path.join(self.src, reldir)
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return
        for name in names:
            rel = (reldir + "/" + name) if reldir else name
            full = os.path.join(self.src, rel)
            if os.path.abspath(full) == self.dest:
                continue
            why = self.filter.rejects(rel)
            if why:
                if why == "excluded":
                    pat = self.filter._match(self.filter.exclude, rel)
                    if pat and rel != pat.rstrip("/") and not rel.startswith(pat.rstrip("/") + "/") and not any(c in pat for c in "*?["):
                        self.rep.warn(rel, "exclude 의 '%s' 와 앞부분이 같아서 이 파일도 제외됩니다 (Jekyll 은 앞부분 일치로 거름)." % pat)
                continue
            if os.path.isdir(full):
                self.read_directories(rel)
            elif has_yaml_header(full):
                self.read_page(rel)
            else:
                self.add_static(rel)

    def add_static(self, rel, collection=None):
        full = os.path.join(self.src, rel)
        st = os.stat(full)
        name = os.path.basename(rel)
        self.static_files.append(
            {
                "relative_path": rel,
                "path": "/" + rel,
                "name": name,
                "basename": os.path.splitext(name)[0],
                "extname": os.path.splitext(name)[1],
                "modified_time": RTime.of(dt.datetime.fromtimestamp(st.st_mtime, self.tz)),
                "collection": collection,
                "_full": full,
            }
        )
        if collection is None and self.is_markdown(rel):
            base = os.path.splitext(name)[0]
            if base.upper() in ("README", "LICENSE", "LICENCE", "COPYING", "CODE_OF_CONDUCT", "CONTRIBUTING", "ISSUE_TEMPLATE", "PULL_REQUEST_TEMPLATE"):
                self.rep.warn(rel, "front matter 없는 md 파일이 그대로 사이트에 복사됩니다. 올리지 않으려면 _config.yml 의 exclude 에 넣으세요.")
            else:
                self.rep.warn(
                    rel,
                    "front matter 없는 md 파일입니다. GitHub Pages 기본 플러그인(jekyll-optional-front-matter)이 이 파일을 "
                    "HTML 페이지로도 만듭니다(재현 빌드는 원본 복사만 함). 올리지 않으려면 exclude 에 넣으세요.",
                )

    def read_text(self, full, rel) -> str | None:
        with open(full, "rb") as f:
            raw = f.read()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            self.rep.error(rel, "UTF-8 이 아닌 글자가 있습니다(%s). 실제 GitHub 빌드가 실패할 수 있습니다. 파일을 UTF-8 로 저장하세요." % e.reason)
            return None

    def split_front_matter(self, text: str, rel: str):
        """(data or None, content, ok, yaml_error) Jekyll read_content 흉내."""
        m = YAML_FRONT_MATTER_RE.match(text)
        if not m:
            self._last_body_line = 1
            self.rep.error(
                rel,
                "front matter 를 닫는 '---' 줄을 찾지 못했습니다. 실제 Jekyll 은 파일 전체를 본문으로 취급하고 "
                "파일 이름으로 제목을 만듭니다 (글 정보 글자가 본문에 그대로 보임, published: false 도 적용 안 됨).",
            )
            return {}, text, True
        content = text[m.end():]
        self._last_body_line = text.count("\n", 0, m.end()) + 1
        data, err, line = yaml_load(m.group(1))
        if err:
            self.rep.error(rel, err, line)
            return None, content, False
        if data is None:
            return {}, content, True
        if not isinstance(data, dict):
            self.rep.error(rel, "front matter 가 '이름: 값' 형식이 아닙니다. 실제 Jekyll 은 이 글의 데이터를 읽지 못합니다.", 2)
            return None, content, False
        return data, content, True

    def read_page(self, rel: str):
        full = os.path.join(self.src, rel)
        text = self.read_text(full, rel)
        if text is None:
            return
        data, content, ok = self.split_front_matter(text, rel)
        data = data or {}
        name = os.path.basename(rel)
        ext = os.path.splitext(name)[1]
        out_rel = rel
        if self.is_markdown(rel):
            out_rel = os.path.splitext(rel)[0] + ".html"
        if data.get("permalink"):
            self.rep.warn(rel, "permalink 는 재현 빌드가 적용하지 않습니다. 원래 경로에 씁니다.")
        dirn = os.path.dirname(rel)
        page = dict(data)
        page.update(
            {
                "content": content,
                "output": None,
                "name": name,
                "path": rel,
                "dir": "/" + (dirn + "/" if dirn else ""),
                "url": "/" + url_escape_path(out_rel),
                "_rel": rel,
                "_body_line": getattr(self, "_last_body_line", 1),
                "_out_rel": out_rel,
                "_ext": ext,
            }
        )
        if data.get("published") is False and not self.cfg.get("unpublished"):
            self.rep.info(rel, "published: false 인 페이지라 출력하지 않습니다.")
            return
        self.pages.append(page)

    def read_collections(self):
        for label, meta in self.cfg["collections"].items():
            if label == "posts":
                continue
            reldir = "_" + label
            cdir = os.path.join(self.src, reldir)
            col = {
                "label": label,
                "docs": [],
                "files": [],
                "relative_directory": reldir,
                "directory": cdir,
                "output": bool(meta.get("output", False)),
                "_meta": meta,
            }
            self.collections[label] = col
            if not os.path.isdir(cdir):
                self.rep.warn(reldir, "컬렉션 '%s' 의 폴더가 없습니다. 목록이 비어 있게 됩니다." % label)
                continue
            entries = []
            for root, dirs, files in os.walk(cdir):
                dirs.sort()
                for fn in sorted(files):
                    full = os.path.join(root, fn)
                    entries.append(os.path.relpath(full, cdir).replace(os.sep, "/"))
            for entry in sorted(entries):
                rel = reldir + "/" + entry
                # 컬렉션 안에서는 항목 자체(하위 경로 포함)와 파일 이름 첫 글자를 본다.
                f = self.filter
                full = os.path.join(cdir, entry)
                why = None
                if os.path.islink(full):
                    real = os.path.realpath(full)
                    if not (real + os.sep).startswith(os.path.realpath(self.src) + os.sep):
                        why = "symlink"
                if not why and not (f.included(entry)):
                    if f.special(entry):
                        why = "special"
                    elif entry.endswith("~"):
                        why = "backup"
                    elif f.excluded(rel):
                        why = "excluded"
                if why:
                    if why in ("special", "backup"):
                        self.rep.warn(rel, "이름이 . _ # ~ 로 시작하거나 ~ 로 끝나는 파일은 Jekyll 이 읽지 않습니다.")
                    else:
                        self.rep.info(rel, "제외 대상(%s)이라 읽지 않습니다." % why)
                    continue
                if has_yaml_header(full):
                    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.md", os.path.basename(entry)):
                        self.rep.warn(
                            rel,
                            "파일 이름은 영문 소문자, 숫자, 하이픈과 .md 만 씁니다 (파일 이름이 글 아이디와 주소가 됩니다).",
                        )
                    self.read_document(col, entry, rel)
                else:
                    with open(full, "rb") as fh:
                        head = fh.read(3)
                    if head == b"\xef\xbb\xbf":
                        self.rep.warn(rel, "파일 맨 앞에 BOM(보이지 않는 글자)이 있어 Jekyll 이 front matter 를 찾지 못합니다. 이 글은 목록에 나오지 않습니다.")
                    elif self.is_markdown(rel):
                        with open(full, "rb") as fh:
                            first_line_b = fh.readline().decode("utf-8", "replace").strip()
                        if re.match(r"^(`{3,}|~{3,})", first_line_b):
                            self.rep.warn(
                                rel,
                                "첫 줄이 '%s' 입니다. Gemini 답의 코드 상자 표시가 함께 복사된 것 같습니다. 글로 인식되지 않아 목록에 나오지 않습니다. "
                                "고치는 방법: 맨 첫 줄과 맨 마지막 줄의 백틱(```) 줄을 지우세요." % first_line_b[:20],
                            )
                        else:
                            self.rep.warn(rel, "첫 줄이 '---' 가 아니라 글로 인식되지 않습니다. 이 글은 목록에 나오지 않습니다.")
                    else:
                        self.rep.info(rel, "front matter 가 없는 파일이라 컬렉션 정적 파일로만 취급합니다.")
                    col["files"].append({"relative_path": rel, "path": "/" + rel, "name": os.path.basename(rel), "_full": full})
            # Jekyll: docs.sort! (날짜, 같거나 비교 불가면 경로)
            col["docs"].sort(key=functools.cmp_to_key(doc_cmp))
        seen: dict = {}
        for col in self.collections.values():
            for d in col["docs"]:
                pid = os.path.splitext(os.path.basename(d["relative_path"]))[0]
                seen.setdefault(pid, []).append(d["relative_path"])
        for pid, paths in seen.items():
            if len(paths) > 1:
                self.rep.warn(paths[1], "파일 이름(글 아이디) '%s' 가 겹칩니다: %s" % (pid, ", ".join(paths)))

    def read_document(self, col: dict, entry: str, rel: str):
        full = os.path.join(self.src, rel)
        text = self.read_text(full, rel)
        if text is None:
            self.docs_excluded.append((rel, "UTF-8 아님"))
            return
        label = col["label"]
        name = os.path.basename(rel)
        ext = os.path.splitext(name)[1]
        data: dict = {"categories": [], "draft": False}
        fm, content, ok = self.split_front_matter(text, rel)
        body_line = getattr(self, "_last_body_line", 1)
        readable = ok
        problem = "" if ok else "front matter 읽기 실패"
        flags: list = [] if ok else [("yaml_broken", None)]
        if ok and fm:
            cats = fm.get("categories")
            if isinstance(cats, str):
                fm = dict(fm)
                fm["categories"] = cats.split()
            data = deep_merge(data, fm)
            if "date" in data:
                try:
                    raw_date = data["date"]
                    data["date"] = to_rtime(raw_date, self.tz)
                    mm = re.match(r"^\s*(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})", raw_date) if isinstance(raw_date, str) else None
                    if mm and not is_calendar_date(*(int(x) for x in mm.groups())):
                        self.rep.warn(
                            rel,
                            "date '%s' 는 달력에 없는 날짜라 Jekyll(Ruby)이 %s 로 바꿔 씁니다. 날짜를 고치세요."
                            % (raw_date.strip(), data["date"].strftime("%Y-%m-%d")),
                        )
                except (ValueError, OverflowError):
                    self.rep.error(
                        rel,
                        "date 값 '%s' 을(를) 날짜로 해석할 수 없습니다. 실제 GitHub 빌드 전체가 실패합니다(사이트는 직전 버전 유지). "
                        "YYYY-MM-DD 형식으로 쓰세요." % rstr(fm.get("date")),
                    )
                    self.fatal = True
                    data.pop("date", None)
                    readable = False
                    problem = "날짜 오류(실제 빌드 실패)"
        if readable:
            # published
            if data.get("published") is False and not self.cfg.get("unpublished"):
                self.docs_excluded.append((rel, "published: false"))
                return
            # populate_title
            m = DATE_FILENAME_RE.match(rel)
            slug = None
            if m:
                fdate, slug, fext = m.groups()
                if not data.get("date") or (isinstance(data.get("date"), dt.datetime) and int(data["date"].timestamp()) == int(self.time.timestamp())):
                    try:
                        data["date"] = ruby_time_parse(fdate, self.tz)
                    except ValueError:
                        self.rep.error(rel, "파일 이름의 날짜 '%s' 가 올바르지 않습니다. 실제 GitHub 빌드가 실패합니다." % fdate)
                        self.fatal = True
            else:
                m2 = DATELESS_FILENAME_RE.match(rel)
                slug, fext = (m2.groups() if m2 else (os.path.splitext(name)[0], ext))
            if data.get("title") is None or data.get("title") is False:
                if self.args.no_auto_title:
                    self.rep.warn(rel, "title 이 없습니다 (--no-auto-title: 빈 값으로 둠).")
                else:
                    data["title"] = titleize_slug(slug)
                    flags.append(("auto_title", data["title"]))
            elif isinstance(data.get("title"), str) and data["title"] == titleize_slug(slug):
                flags.append(("same_as_auto", data["title"]))
            data.setdefault("slug", slug)
            if not data.get("slug"):
                data["slug"] = slug
            if not data.get("ext"):
                data["ext"] = fext
            cats = data.get("categories") or []
            if not isinstance(cats, list):
                cats = [cats]
            extra = data.get("category")
            if extra is not None:
                cats = cats + [extra]
            data["categories"] = list(dict.fromkeys(rstr(c) for c in cats))
            tags = data.get("tags", data.get("tag"))
            if isinstance(tags, str):
                tags = tags.split()
            data["tags"] = list(tags) if isinstance(tags, list) else ([] if tags is None else [tags])
        else:
            # YAML 오류: 실제 Jekyll 은 published 를 모른 채 글을 남긴다.
            pass
        if isinstance(data.get("title"), (int, float)) and not isinstance(data.get("title"), bool):
            self.rep.warn(rel, "title 이 숫자로 읽힙니다. 큰따옴표로 감싸세요.")
        cleaned = rel[: len(rel) - len(ext)] if ext else rel
        cleaned = cleaned[len(col["relative_directory"]):]
        url = "/%s%s.html" % (label, cleaned)
        slug_for_id = data.get("slug") or os.path.splitext(name)[0]
        doc = dict(data)
        doc.update(
            {
                "content": content,
                "output": None,
                "relative_path": rel,
                "path": rel,  # Jekyll DocumentDrop 의 path 는 relative_path 와 같음
                "collection": label,
                "url": url_escape_path(url),
                "id": "%s/%s" % (os.path.dirname(url), slug_for_id),
                "excerpt": None,
                "next": None,
                "previous": None,
                "_full": full,
                "_ext": ext,
                "_readable": readable,
                "_problem": problem,
                "_flags": flags,
                "_body_line": body_line,
                "_raw_content": content,
            }
        )
        if "date" not in doc:
            doc["date"] = None
        col["docs"].append(doc)

    # ---- 렌더
    def payload(self) -> dict:
        site = dict((k, v) for k, v in self.cfg.items() if k not in ("collections",))
        site.update(
            {
                "time": self.time,
                "pages": self.pages,
                "static_files": [dict((k, v) for k, v in s.items() if not k.startswith("_")) for s in self.static_files],
                "html_pages": [p for p in self.pages if p["_out_rel"].endswith((".html", ".htm"))],
                "collections": [
                    {"label": c["label"], "docs": c["docs"], "files": c["files"], "relative_directory": c["relative_directory"], "output": c["output"]}
                    for c in sorted(self.collections.values(), key=lambda c: c["label"])
                ],
                "documents": [d for c in self.collections.values() for d in c["docs"]],
                "data": self.data,
                "posts": [],
                "related_posts": [],
                "categories": {},
                "tags": {},
            }
        )
        for label, c in self.collections.items():
            site[label] = c["docs"]
        return {"site": site, "jekyll": {"version": JEKYLL_VERSION, "environment": "production"}, "paginator": None}

    def render_liquid(self, source: str, rel: str, payload: dict, page: dict, line_offset: int = 0) -> str | None:
        probs = liquid4_syntax_problems(source)
        if probs:
            for ln, why in probs:
                self.rep.error(
                    rel,
                    "Liquid 구문 오류: %s. 실제 GitHub 빌드 전체가 실패합니다(사이트는 직전 버전 유지). "
                    "고치는 방법: 괄호를 닫거나, 그 부분을 {%% raw %%} 와 {%% endraw %%} 로 감싸세요." % why,
                    ln + line_offset,
                )
            self.fatal = True
            return None
        try:
            tpl = self.env.parse(source, name=rel)
        except Exception as e:
            # Jekyll 의 Liquid error_mode 는 warn: 엄격 해석이 실패하면 경고 후 느슨하게 다시 해석한다.
            try:
                tpl = self.env_lax.parse(source, name=rel)
                self.rep.warn(rel, "Liquid 문법 경고: %s (실제 Jekyll 은 경고만 하고 진행하며, 잘못된 부분은 빈 값이 됩니다)" % first_line(e))
            except Exception:
                self.rep.error(rel, "Liquid 문법 오류: %s (실제 GitHub 빌드 전체가 실패합니다)" % first_line(e))
                self.fatal = True
                return None
        check_template_usage(tpl, rel, self.rep)
        ctx = dict(payload)
        ctx["page"] = page
        ctx["layout"] = None
        ctx["content"] = None
        try:
            return tpl.render(ctx)
        except Exception as e:
            self.rep.error(rel, "Liquid 실행 오류: %s (실제 GitHub 빌드 전체가 실패합니다)" % first_line(e))
            self.fatal = True
            return None

    def render(self):
        payload = self.payload()
        # 1) 컬렉션 글 먼저 (Jekyll site.rb render_docs)
        for col in self.collections.values():
            for doc in col["docs"]:
                rel = doc["relative_path"]
                out = doc["content"]
                if has_liquid_construct(out):
                    self.rep.warn(rel, "본문에 {{ 또는 {% 가 있어 Liquid 로 처리됩니다. 글자가 사라지거나 빌드가 실패할 수 있습니다.")
                    r = self.render_liquid(out, rel, payload, doc, doc.get("_body_line", 1) - 1)
                    out = r if r is not None else out
                if self.is_markdown(rel):
                    out = self.kd.convert(out)
                doc["content"] = out
                doc["output"] = out
                layout = doc.get("layout")
                if layout not in (None, "", "none", "null") and col["output"]:
                    self.rep.warn(rel, "layout '%s' 는 재현 빌드가 적용하지 않습니다." % layout)
                # excerpt (Jekyll Excerpt: 원문 본문의 첫 구분자 앞부분을 변환)
                sep = rstr(doc.get("excerpt_separator") if doc.get("excerpt_separator") is not None else self.cfg.get("excerpt_separator"))
                if sep:
                    head = doc["_raw_content"].split(sep, 1)[0]
                    doc["excerpt"] = self.kd.convert(head) if self.is_markdown(rel) else head
                else:
                    doc["excerpt"] = None
        # 2) 페이지 (render_pages)
        for page in self.pages:
            rel = page["_rel"]
            out = page["content"]
            if has_liquid_construct(out):
                r = self.render_liquid(out, rel, payload, page, page.get("_body_line", 1) - 1)
                out = r if r is not None else out
            if self.is_markdown(rel):
                out = self.kd.convert(out)
                self.rep.info(rel, "md 페이지는 실제 GitHub Pages 에서 테마 레이아웃이 씌워집니다. 재현 빌드는 본문만 씁니다.")
            page["content"] = out
            layout = page.get("layout")
            if layout not in (None, "", "none", "null"):
                self.rep.warn(
                    rel,
                    "layout: %s 가 지정되어 있습니다. _layouts 가 없으면 실제 GitHub Pages 는 기본 테마의 레이아웃을 씌울 수 있습니다 "
                    "(JSON 파일이면 깨짐). layout: null 을 권장합니다. 재현 빌드는 레이아웃을 적용하지 않습니다." % rstr(layout),
                )
            page["output"] = out

    # ---- 쓰기
    def write(self):
        dest = self.dest
        src_real = os.path.realpath(self.src)
        dest_real = os.path.realpath(dest)
        if dest_real in ("/", src_real) or (src_real + os.sep).startswith(dest_real + os.sep):
            raise SystemExit("dest 경로가 위험합니다(소스와 같거나 소스를 포함): %s" % dest)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        os.makedirs(dest, exist_ok=True)
        if self.fatal and not self.args.keep_on_fatal:
            # 실제 GitHub 빌드는 실패하고 직전 배포가 그대로 보인다. 성공한 것처럼 보이는 결과를 남기지 않는다.
            lines = [
                "재현 빌드 실패: 실제 GitHub Pages 빌드라면 실패했을 오류가 있어 결과를 만들지 않았습니다.",
                "실제 사이트는 직전에 성공한 버전을 계속 보여 줍니다.",
                "결과를 보며 원인을 찾으려면 build.py 에 --keep-on-fatal 을 붙여 다시 실행하세요.",
                "",
            ]
            lines += [self.rep.format_item(i) for i in self.rep.errors]
            with open(os.path.join(dest, "BUILD-FAILED.txt"), "w", encoding="utf-8") as f:
                f.write(safe_text("\n".join(lines)) + "\n")
            self.wrote_output = False
            return
        self.wrote_output = True
        for s in self.static_files:
            target = os.path.join(dest, s["relative_path"])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(s["_full"], target)
        for col in self.collections.values():
            if not col["output"]:
                continue
            self.rep.warn(col["relative_directory"], "output: true 컬렉션은 재현 빌드가 단순 출력만 합니다(레이아웃 없음).")
            for doc in col["docs"]:
                target = os.path.join(dest, urllib.parse.unquote(doc["url"]).lstrip("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(doc["output"] or "")
        for page in self.pages:
            target = os.path.join(dest, page["_out_rel"])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(page["output"] or "")

    def report_doc_visibility(self):
        """자동 제목, YAML 오류 글이 posts.json 에 실제로 들어갔는지 보고 메시지를 정한다."""
        ids = None
        for page in self.pages:
            if page["_out_rel"] == "posts.json" and page.get("output"):
                try:
                    data = json.loads(page["output"])
                    ids = {str(p.get("id")) for p in data.get("posts", []) if isinstance(p, dict)}
                except Exception:
                    ids = None
        for col in self.collections.values():
            for doc in col["docs"]:
                rel = doc["relative_path"]
                pid = os.path.basename(rel).replace(".md", "")  # 템플릿의 split: "/" | last | remove: ".md"
                if ids is None:
                    where = "posts.json 을 확인하지 못해 사이트 표시 여부는 알 수 없습니다."
                    shown = None
                else:
                    shown = pid in ids
                    where = (
                        "이 글은 posts.json 에 들어가 사이트에 나옵니다."
                        if shown
                        else "이 글은 posts.json 에서 빠져 사이트에 나오지 않습니다."
                    )
                for kind, val in doc.get("_flags", []):
                    if kind == "auto_title":
                        self.rep.warn(rel, "title 이 없어 Jekyll 이 파일 이름으로 제목(\"%s\")을 만듭니다. %s title 을 넣으세요." % (val, where))
                    elif kind == "same_as_auto":
                        self.rep.warn(
                            rel,
                            "제목 \"%s\" 이 파일 이름으로 만든 자동 제목과 같습니다. %s%s"
                            % (val, where, " 제목을 바꾸세요(한글 제목 권장)." if shown is False else ""),
                        )
                    elif kind == "yaml_broken":
                        self.rep.warn(
                            rel,
                            "실제 Jekyll 은 이 글의 front matter 를 버리고 빈 데이터(제목, 날짜 없음)로 목록에 남깁니다. "
                            "published: false 도 적용되지 않습니다. %s" % where,
                        )

    def validate_outputs(self):
        for page in self.pages:
            if page["_out_rel"].lower().endswith(".json"):
                try:
                    json.loads(page["output"] or "")
                except json.JSONDecodeError as e:
                    self.rep.error(page["_rel"], "출력이 올바른 JSON 이 아닙니다: %s (줄 %d, 칸 %d)" % (e.msg, e.lineno, e.colno))


def doc_cmp(a: dict, b: dict) -> int:
    c = rcmp(a.get("date"), b.get("date")) if (a.get("date") is not None and b.get("date") is not None) else None
    if c is None or c == 0:
        c = rcmp(a["_full"], b["_full"]) or 0
    return c


def first_line(e: Exception) -> str:
    s = str(e).strip()
    return s.splitlines()[0] if s else type(e).__name__


# --------------------------------------------------------------------------
# Liquid 환경 (Liquid 4.0.4 + Jekyll 3.10 필터)
# --------------------------------------------------------------------------

LIQUID4_FILTERS = set(
    "size downcase upcase capitalize escape h escape_once url_encode url_decode slice truncate truncatewords split "
    "strip lstrip rstrip strip_html strip_newlines join sort sort_natural where uniq reverse map compact replace "
    "replace_first remove remove_first append concat prepend newline_to_br date first last abs plus minus times "
    "divided_by modulo round ceil floor at_least at_most default".split()
)
JEKYLL_FILTERS = set(
    "markdownify smartify sassify scssify slugify xml_escape cgi_escape uri_escape normalize_whitespace number_of_words "
    "array_to_sentence_string jsonify where where_exp to_integer sort pop push shift unshift sample inspect absolute_url "
    "relative_url strip_index group_by group_by_exp date_to_string date_to_long_string date_to_xmlschema date_to_rfc822".split()
)
ALLOWED_FILTERS = LIQUID4_FILTERS | JEKYLL_FILTERS
NOT_IN_LIQUID4_TAGS = ("render", "echo", "liquid", "#", "doc", "include")
UNREPRODUCED_FILTERS = {"sassify", "scssify", "smartify", "where_exp", "group_by_exp", "sample"}


_LIQ_TOKEN_RE = re.compile(r"\{%.*?%\}|\{\{.*?\}\}?|\{%|\{\{", re.S)
_LIQ_VAR_OK_RE = re.compile(r"\A\{\{-?(.*?)-?\}\}\Z", re.S)
_LIQ_RAW_OPEN_RE = re.compile(r"\A\{%-?\s*raw\s*-?%\}\Z")
# Liquid 4 Raw 태그의 FullTokenPossiblyInvalid: 토큰 끝에 {% endraw %} 가 붙어 있어도 닫힌 것으로 본다
_LIQ_RAW_CLOSE_RE = re.compile(r"\A(.*)\{%-?\s*(\w+)\s*(.*)?-?%\}\Z", re.S)


def liquid4_syntax_problems(src: str):
    """Liquid 4.0.4 토크나이저처럼 나눠, 닫히지 않은 {{ 와 {% 를 찾는다. [(줄, 설명)].

    Liquid 4 는 이런 경우 error_mode 와 관계없이 구문 오류를 내므로 Jekyll 빌드가 실패한다.
    {% raw %} 안은 검사하지 않는다 (코드 블록 안은 검사함: Liquid 는 마크다운 코드 블록을 모름).
    """
    probs = []
    in_raw = False
    raw_line = 0
    for m in _LIQ_TOKEN_RE.finditer(src or ""):
        tok = m.group(0)
        line = src.count("\n", 0, m.start()) + 1
        if in_raw:
            mm = _LIQ_RAW_CLOSE_RE.match(tok)
            if mm and mm.group(2) == "endraw":
                in_raw = False
            continue
        if tok.startswith("{%"):
            if tok == "{%":
                probs.append((line, "'{%' 가 '%}' 로 닫히지 않았습니다"))
            elif _LIQ_RAW_OPEN_RE.match(tok):
                in_raw, raw_line = True, line
        elif not _LIQ_VAR_OK_RE.match(tok):
            probs.append((line, "'{{' 가 '}}' 로 닫히지 않았습니다"))
    if in_raw:
        probs.append((raw_line, "'{% raw %}' 를 닫는 '{% endraw %}' 가 없습니다"))
    return probs


def check_template_usage(tpl, rel: str, rep: Reporter):
    try:
        an = tpl.analyze()
    except Exception:
        return
    for name in an.filters:
        if name not in ALLOWED_FILTERS:
            rep.warn(rel, "필터 '%s' 는 Liquid 4.0.4/Jekyll 3.10 에 없습니다. GitHub 에서는 아무 일도 하지 않고 값이 그대로 나옵니다." % name)
        elif name in UNREPRODUCED_FILTERS:
            rep.warn(rel, "필터 '%s' 는 재현 빌드에서 대략적으로만 흉내 냅니다." % name)


def _item_property(ctx, item, prop):
    cur = item
    for attr in rstr(prop).split("."):
        if nil(cur):
            raise ctx.error("undefined method `[]' for nil (속성 %s)" % prop)
        if isinstance(cur, dict):
            cur = cur.get(attr)
        elif isinstance(cur, str):
            cur = attr if attr in cur else None
        elif isinstance(cur, (list, tuple)):
            if re.fullmatch(r"-?\d+", attr):
                i = int(attr)
                cur = cur[i] if -len(cur) <= i < len(cur) else None
            else:
                raise ctx.error("no implicit conversion of String into Integer (속성 %s)" % prop)
        else:
            cur = None
    return None if nil(cur) else cur


def _ruby_array(v):
    if nil(v):
        return []
    if isinstance(v, (list, tuple)):
        return list(v)
    if isinstance(v, dict):
        return [[k, x] for k, x in v.items()]
    return [v]


def _liquid4_to_date(v, tz):
    if isinstance(v, (dt.datetime, dt.date)):
        return v
    if isinstance(v, bool) or nil(v):
        return None
    if isinstance(v, int):
        return RTime.of(dt.datetime.fromtimestamp(v, tz))
    if isinstance(v, str):
        if not v:
            return None
        s = v.lower()
        if s in ("now", "today"):
            return RTime.of(dt.datetime.now(tz))
        if re.fullmatch(r"\d+", s):
            return RTime.of(dt.datetime.fromtimestamp(int(s), tz))
        try:
            return ruby_time_parse(s, tz)
        except ValueError:
            return None
    return None


def make_liquid_env(site: Site, lax: bool = False) -> Environment:
    env = Environment(strict_filters=False, parser=LaxLegacyParser) if lax else Environment(strict_filters=False)
    for t in NOT_IN_LIQUID4_TAGS:
        env.tags.pop(t, None)
    for name in list(env.filters):
        if name not in LIQUID4_FILTERS:
            env.filters.pop(name)
    tz = site.tz
    kd = site.kd
    cfg = site.cfg

    def f_jsonify(ctx, left):
        return ruby_json(left)

    def f_markdownify(ctx, left):
        return kd.convert(rstr(left))

    def f_smartify(ctx, left):
        return kd.md.renderInline(rstr(left))

    def f_passthrough(ctx, left, *a):
        return left

    def f_where(ctx, left, prop=None, value=None):
        if nil(prop) or nil(value):
            return left
        if isinstance(left, dict):
            left = list(left.values())
        if not isinstance(left, (list, tuple)):
            return left
        target = rstr(value)
        out = []
        for o in left:
            vals = [rstr(x) for x in _ruby_array(_item_property(ctx, o, prop))]
            if target in vals:
                out.append(o)
        return out

    def f_where_exp(ctx, left, variable=None, expression=None):
        if isinstance(left, dict):
            left = list(left.values())
        if not isinstance(left, (list, tuple)):
            return left
        tpl = env.parse("{%% if %s %%}1{%% endif %%}" % rstr(expression))
        return [o for o in left if tpl.render({rstr(variable): o, "site": ctx.context.resolve("site") if hasattr(ctx.context, "resolve") else None}) == "1"]

    def f_sort(ctx, left, prop=None, nils="first"):
        if nil(left):
            raise ctx.error("Cannot sort a null object.")
        arr = _ruby_array(left) if not isinstance(left, str) else None
        if arr is None:
            raise ctx.error("undefined method `sort' for String")
        if nil(prop):
            def c0(a, b):
                r = rcmp(a, b)
                if r is None:
                    raise ctx.error("comparison of %s with %s failed" % (type(a).__name__, type(b).__name__))
                return r
            return sorted(arr, key=functools.cmp_to_key(c0))
        if nils == "first":
            order = -1
        elif nils == "last":
            order = 1
        else:
            raise ctx.error("Invalid nils order: '%s' is not a valid nils order. It must be 'first' or 'last'." % nils)
        pairs = [(_item_property(ctx, i, prop), i) for i in arr]

        def c(a, b):
            ap, bp = a[0], b[0]
            if ap is not None and bp is None:
                return -order
            if ap is None and bp is not None:
                return order
            r = rcmp(ap, bp)
            if r is None:
                raise ctx.error("comparison of Array with Array failed (정렬 기준 '%s' 의 값 종류가 섞여 있습니다)" % prop)
            return r

        # 주의: Ruby sort! 는 안정 정렬이 아니어서 기준 값이 같은 항목의 순서는 실제 Jekyll 과 다를 수 있다.
        return [p[1] for p in sorted(pairs, key=functools.cmp_to_key(c))]

    def f_date(ctx, left, fmt=None):
        if nil(fmt) or rstr(fmt) == "":
            return left
        d = _liquid4_to_date(left, tz)
        if d is None:
            return left
        return ruby_strftime(d, rstr(fmt))

    def _time(ctx, v):
        d = _liquid4_to_date(v, tz)
        if d is None:
            raise ctx.error("Invalid Date: '%s' is not a valid datetime." % rinspect(v))
        if not isinstance(d, dt.datetime):
            d = dt.datetime(d.year, d.month, d.day, tzinfo=tz)
        return d.astimezone(tz)

    def f_date_to_xmlschema(ctx, v):
        if nil(v) or rstr(v) == "":
            return v
        return _time(ctx, v).isoformat()

    def f_date_to_rfc822(ctx, v):
        if nil(v) or rstr(v) == "":
            return v
        return ruby_strftime(_time(ctx, v), "%a, %d %b %Y %H:%M:%S %z")

    def _ordinal(n):
        if 11 <= n % 100 <= 13:
            return "th"
        return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")

    def _stringify(ctx, v, month, typ=None, style=None):
        if nil(v) or rstr(v) == "":
            return v
        t = _time(ctx, v)
        if typ == "ordinal":
            day = "%d%s" % (t.day, _ordinal(t.day))
            if style == "US":
                return ruby_strftime(t, "%s %s, %%Y" % (month, day))
            return ruby_strftime(t, "%s %s %%Y" % (day, month))
        return ruby_strftime(t, "%%d %s %%Y" % month)

    def f_date_to_string(ctx, v, typ=None, style=None):
        return _stringify(ctx, v, "%b", typ, style)

    def f_date_to_long_string(ctx, v, typ=None, style=None):
        return _stringify(ctx, v, "%B", typ, style)

    def f_slugify(ctx, v, mode=None):
        if nil(v):
            return None
        s = rstr(v)
        mode = rstr(mode) or "default"
        if mode == "none":
            return s
        if mode == "raw":
            r = re.sub(r"\s+", "-", s)
        elif mode == "pretty":
            r = re.sub(r"[^\w._~!$&'()+,;=@]+|_(?=_)", "-", s)
        elif mode == "ascii":
            r = re.sub(r"[^a-zA-Z0-9]+", "-", s)
        else:
            r = re.sub(r"[\W_]+", "-", s)
        return re.sub(r"^-+|-+$", "", r).lower()

    def f_xml_escape(ctx, v):
        return html.escape(rstr(v), quote=True).replace("&#x27;", "&#39;")

    def f_cgi_escape(ctx, v):
        return urllib.parse.quote_plus(rstr(v))

    def f_uri_escape(ctx, v):
        return urllib.parse.quote(rstr(v), safe="!*'();:@&=+$,/?#[]~%")

    def f_normalize_whitespace(ctx, v):
        return re.sub(r"\s+", " ", rstr(v)).strip()

    def f_number_of_words(ctx, v, mode=None):
        return len(rstr(v).split())

    def f_array_to_sentence_string(ctx, arr, connector="and"):
        a = [rstr(x) for x in _ruby_array(arr)]
        if not a:
            return ""
        if len(a) == 1:
            return a[0]
        if len(a) == 2:
            return "%s %s %s" % (a[0], connector, a[1])
        return "%s, %s %s" % (", ".join(a[:-1]), connector, a[-1])

    def f_to_integer(ctx, v):
        if v is True:
            return 1
        if v is False:
            return 0
        m = re.match(r"\s*[-+]?\d+", rstr(v))
        return int(m.group()) if m else 0

    def f_pop(ctx, arr, num=1):
        if not isinstance(arr, list):
            return arr
        n = f_to_integer(ctx, num)
        return arr[: max(0, len(arr) - n)]

    def f_push(ctx, arr, item=None):
        return arr + [item] if isinstance(arr, list) else arr

    def f_shift(ctx, arr, num=1):
        return arr[f_to_integer(ctx, num):] if isinstance(arr, list) else arr

    def f_unshift(ctx, arr, item=None):
        return [item] + arr if isinstance(arr, list) else arr

    def f_sample(ctx, arr, num=1):
        if not isinstance(arr, list) or not arr:
            return arr
        n = f_to_integer(ctx, num)
        return random.choice(arr) if n == 1 else random.sample(arr, min(n, len(arr)))

    def f_inspect(ctx, v):
        return html.escape(rinspect(v), quote=False)

    def f_relative_url(ctx, v):
        if nil(v):
            return None
        base = rstr(cfg.get("baseurl")).strip()
        parts = [p for p in (base, rstr(v)) if p != ""]
        return "".join(p if p.startswith("/") else "/" + p for p in parts) or "/"

    def f_absolute_url(ctx, v):
        if nil(v):
            return None
        return rstr(cfg.get("url")).rstrip("/") + f_relative_url(ctx, v)

    def f_strip_index(ctx, v):
        s = rstr(v)
        return re.sub(r"/index\.html?$", "/", s)

    def f_group_by(ctx, left, prop=None):
        groups: dict = {}
        for item in _ruby_array(left):
            key = rstr(_item_property(ctx, item, prop))
            groups.setdefault(key, []).append(item)
        return [{"name": k, "items": v, "size": len(v)} for k, v in groups.items()]

    reg = {
        "jsonify": f_jsonify,
        "markdownify": f_markdownify,
        "smartify": f_smartify,
        "sassify": f_passthrough,
        "scssify": f_passthrough,
        "where": f_where,
        "where_exp": f_where_exp,
        "sort": f_sort,
        "date": f_date,
        "date_to_xmlschema": f_date_to_xmlschema,
        "date_to_rfc822": f_date_to_rfc822,
        "date_to_string": f_date_to_string,
        "date_to_long_string": f_date_to_long_string,
        "slugify": f_slugify,
        "xml_escape": f_xml_escape,
        "cgi_escape": f_cgi_escape,
        "uri_escape": f_uri_escape,
        "normalize_whitespace": f_normalize_whitespace,
        "number_of_words": f_number_of_words,
        "array_to_sentence_string": f_array_to_sentence_string,
        "to_integer": f_to_integer,
        "pop": f_pop,
        "push": f_push,
        "shift": f_shift,
        "unshift": f_unshift,
        "sample": f_sample,
        "inspect": f_inspect,
        "relative_url": f_relative_url,
        "absolute_url": f_absolute_url,
        "strip_index": f_strip_index,
        "group_by": f_group_by,
    }
    env.filters.update(reg)
    return env


# --------------------------------------------------------------------------
# 실행
# --------------------------------------------------------------------------


def build(args) -> tuple[int, Site, Reporter]:
    rep = Reporter(quiet=args.quiet)
    site = Site(args, rep)
    site.read()
    site.render()
    site.write()
    site.validate_outputs()
    site.report_doc_visibility()
    return (1 if rep.errors else 0), site, rep


def summary(site: Site) -> list[str]:
    lines = ["재현 빌드: %s -> %s" % (site.src, site.dest)]
    lines.append("site.time: %s, timezone: %s, unpublished 포함: %s" % (site.time, site.cfg.get("timezone") or "UTC", "예" if site.cfg.get("unpublished") else "아니오"))
    for label, col in site.collections.items():
        lines.append("컬렉션 %s: 글 %d개" % (label, len(col["docs"])))
        for d in col["docs"]:
            lines.append(
                "  - %s | 제목: %s | 날짜: %s%s"
                % (
                    d["relative_path"],
                    rstr(d.get("title")) or "(없음)",
                    rstr(d.get("date")) or "(없음)",
                    (" | " + d["_problem"]) if d.get("_problem") else "",
                )
            )
    for rel, why in site.docs_excluded:
        lines.append("  제외: %s (%s)" % (rel, why))
    lines.append("페이지 %d개, 정적 파일 %d개 출력" % (len(site.pages), len(site.static_files)))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="GitHub Pages(Jekyll 3.10) 재현 빌드")
    ap.add_argument("--src", default=DEFAULT_SRC, help="사이트 소스 폴더 (기본: %(default)s)")
    ap.add_argument("--dest", default=DEFAULT_DEST, help="출력 폴더, 매번 비우고 새로 만듦 (기본: %(default)s)")
    ap.add_argument("--unpublished", action="store_true", help="published: false 글도 포함")
    ap.add_argument("--no-auto-title", action="store_true", help="title 이 없을 때 파일 이름으로 제목을 만들지 않음(실제 Jekyll 과 다름)")
    ap.add_argument("--time", help="site.time 고정 (예: 2026-12-01T09:00:00+09:00)")
    ap.add_argument("--report-json", help="오류와 경고를 JSON 파일로도 저장")
    ap.add_argument("--quiet", action="store_true", help="참고 메시지 숨김")
    ap.add_argument("--keep-on-fatal", action="store_true", help="실제 GitHub 빌드가 실패할 오류가 있어도 출력 폴더에 결과를 남김 (원인 조사용)")
    args = ap.parse_args(argv)
    code, site, rep = build(args)
    for line in summary(site):
        print(safe_text(line))
    rep.print_all()
    if site.fatal:
        print("결과: 실제 GitHub 빌드라면 실패했을 오류가 있습니다 (사이트는 직전 버전 유지).")
        if not args.keep_on_fatal:
            print("      출력 폴더에는 BUILD-FAILED.txt 만 남겼습니다 (--keep-on-fatal 로 결과 유지 가능).")
    print("결과: 오류 %d개, 경고 %d개 -> %s" % (len(rep.errors), len(rep.warnings), "실패(종료 코드 1)" if code else "성공"))
    if args.report_json:
        with open(args.report_json, "w", encoding="utf-8") as f:
            json.dump({"exit_code": code, "fatal_on_github": site.fatal, "items": rep.items, "summary": summary(site)}, f, ensure_ascii=False, indent=2)
    return code


if __name__ == "__main__":
    sys.exit(main())
