#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
글 검사기 (개발 C)

_counseling/ (심리상담), _supervision/ (수퍼비전) 폴더의 글 파일을 검사해
비전공자가 자주 하는 실수를 한국어로 알려 준다.

사용법
  python3 tools/check_posts.py                         # 기본 사이트의 두 폴더 전체
  python3 tools/check_posts.py _supervision/2027-01-spring.md   # 파일 하나 (사이트 폴더 기준 또는 절대 경로)
  python3 tools/check_posts.py --src /다른/사이트
  python3 tools/check_posts.py --strict                # 경고도 실패로 처리
  python3 tools/check_posts.py --json                  # 결과를 JSON 으로 출력 (자동화용)

종료 코드: 오류가 있으면 1 (--strict 이면 경고가 있어도 1), 없으면 0.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as jb  # noqa: E402  같은 폴더의 재현 빌드 모듈

import yaml  # noqa: E402

DEFAULT_SRC = jb.DEFAULT_SRC
COLLECTIONS = ("counseling", "supervision")
KNOWN_KEYS = ["title", "date", "status", "summary", "apply", "apply_url", "published", "example"]
EXTRA_OK_KEYS = {"layout"}  # 쓰지 않지만 문제는 없는 값
STATUS_ALLOWED = {"open": "모집중", "always": "상시 신청", "closed": "마감"}
STATUS_HINTS = {
    "모집중": "open", "모집 중": "open", "모집": "open", "상시": "always", "상시신청": "always", "상시 신청": "always",
    "마감": "closed", "종료": "closed",
}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.md$")
MIDDLE_DOT = "\u00b7"
EM_DASH = "\u2014"


class Issue:
    def __init__(self, level, path, message, line=None, fix=None):
        self.level = level  # "error" | "warning" | "info"
        self.path = path
        self.message = message
        self.line = line
        self.fix = fix

    def as_dict(self):
        return {"level": self.level, "path": self.path, "line": self.line, "message": self.message, "fix": self.fix}


class DupKeyLoader(jb.PsychLikeLoader):
    """같은 이름이 두 번 나오면 기록하는 YAML 로더 (마지막 값이 쓰임).

    재현 빌드와 같은 로더를 바탕으로 해, 2027-02-30 같은 달력에 없는 날짜는 글자로 읽는다 (Ruby Psych 와 같음).
    """

    def construct_mapping(self, node, deep=False):
        seen = {}
        for key_node, _ in node.value:
            try:
                key = self.construct_object(key_node, deep=deep)
            except Exception:
                continue
            if isinstance(key, (str, int, float, bool)) or key is None:
                if key in seen:
                    self.duplicates.append((key, key_node.start_mark.line + 1))
                seen[key] = True
        return super().construct_mapping(node, deep=deep)


def load_front_matter_yaml(text):
    """(data, 중복 목록, 오류 메시지, 오류 줄, 고치는 방법)."""
    loader = DupKeyLoader(text)
    loader.duplicates = []
    try:
        data = loader.get_single_data()
        return data, loader.duplicates, None, None, None
    except yaml.YAMLError as e:
        msg, line, fix = jb.yaml_error_info(e, text)
        return None, [], msg, line, fix
    except Exception as e:
        return None, [], "글 정보를 해석하지 못했습니다 (%s)" % e, None, None
    finally:
        loader.dispose()


def auto_title_for(name):
    """Jekyll 이 title 이 없을 때 만드는 제목 (파일 이름 날짜는 빼고 단어 첫 글자를 대문자로)."""
    m = jb.DATE_FILENAME_RE.match(name)
    if m:
        slug = m.group(2)
    else:
        slug = os.path.splitext(name)[0]
    return jb.titleize_slug(slug)


def key_line(fm_lines, key):
    for i, ln in enumerate(fm_lines):
        if re.match(r"^%s\s*:" % re.escape(key), ln):
            return i + 2  # 1번째 줄은 '---'
    return None


def suggest_filename(name):
    base, ext = os.path.splitext(name)
    if base.lower().endswith(".md"):
        base = base[:-3]
    s = unicodedata.normalize("NFKC", base).lower()
    s = re.sub(r"[\s_.]+", "-", s)
    s = re.sub(r"[^a-z0-9-]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return (s or "post-name") + ".md"


class Checker:
    def __init__(self, src):
        self.src = os.path.abspath(src)
        self.issues: list[Issue] = []
        self.checked = 0
        self.ids: dict[str, list[str]] = {}
        self.cfg_tz = self._load_tz()

    def _load_tz(self):
        rep = jb.Reporter()
        # kramdown 기호 변환은 사이트 _config.yml 의 kramdown.typographic_symbols 를 따른다 (빌드와 같은 계산)
        self.typo_syms = dict(jb._KD_SYMS_DEFAULT)
        try:
            cfg = jb.load_config(self.src, rep)
            self.typo_syms = jb.Kramdown(cfg.get("kramdown") or {}).syms
            return jb.resolve_tz(cfg, rep)
        except Exception:
            return dt.timezone.utc

    def rel(self, full):
        try:
            r = os.path.relpath(full, self.src)
        except ValueError:
            return full
        return full if r.startswith("..") else r.replace(os.sep, "/")

    def add(self, level, full, message, line=None, fix=None):
        self.issues.append(Issue(level, self.rel(full), message, line, fix))

    # ------------------------------------------------------------------
    def collect(self, targets):
        files = []
        if not targets:
            for c in COLLECTIONS:
                d = os.path.join(self.src, "_" + c)
                if not os.path.isdir(d):
                    self.issues.append(Issue("warning", "_" + c, "폴더가 없습니다."))
                    continue
                files.extend(self._walk(d))
        else:
            for t in targets:
                p = t if os.path.isabs(t) else (t if os.path.exists(t) else os.path.join(self.src, t))
                p = os.path.abspath(p)
                if os.path.isdir(p):
                    files.extend(self._walk(p))
                elif os.path.isfile(p):
                    files.append(p)
                else:
                    self.issues.append(Issue("error", t, "파일이나 폴더를 찾을 수 없습니다."))
        return files

    @staticmethod
    def _walk(d):
        out = []
        for root, dirs, fns in os.walk(d):
            dirs.sort()
            for fn in sorted(fns):
                out.append(os.path.join(root, fn))
        return out

    def run(self, targets):
        for f in self.collect(targets):
            self.check_file(f)
        lower_map: dict[str, list[str]] = {}
        for pid, paths in self.ids.items():
            lower_map.setdefault(pid.lower(), []).extend(paths)
            if len(paths) > 1:
                self.issues.append(
                    Issue(
                        "error",
                        paths[1],
                        "글 아이디(파일 이름) '%s' 가 겹칩니다: %s" % (pid, ", ".join(paths)),
                        fix="두 폴더를 통틀어 파일 이름이 서로 달라야 합니다. 한쪽 이름을 바꾸세요.",
                    )
                )
        for low, paths in lower_map.items():
            names = {os.path.splitext(os.path.basename(p))[0] for p in paths}
            if len(names) > 1:
                self.issues.append(
                    Issue("warning", paths[-1], "대소문자만 다른 파일 이름이 있습니다: %s" % ", ".join(paths), fix="파일 이름은 모두 소문자로 쓰세요.")
                )

    # ------------------------------------------------------------------
    def check_file(self, full):
        name = os.path.basename(full)
        rel = self.rel(full)
        if name.startswith(".") and name in (".DS_Store", ".gitkeep", ".keep"):
            return
        self.checked += 1
        base_noext = os.path.splitext(name)[0]

        # 1. 파일 이름
        if name.startswith((".", "_", "#", "~")) or name.endswith("~"):
            self.add("error", full, "이름이 . _ # ~ 로 시작하거나 ~ 로 끝나는 파일은 사이트가 읽지 않습니다.", fix="이름을 %s 처럼 바꾸세요." % suggest_filename(name))
        elif not name.lower().endswith(".md"):
            if name.lower().endswith((".md.txt", ".txt", ".markdown", ".docx", ".hwp")):
                self.add("error", full, "확장자가 .md 가 아닙니다 (%s)." % os.path.splitext(name)[1], fix="파일 이름 끝을 .md 로 바꾸세요. 예: %s" % suggest_filename(name))
            else:
                self.add("error", full, "글 파일은 .md 로 끝나야 합니다.", fix="예: %s" % suggest_filename(name))
        elif not NAME_RE.match(name):
            reasons = []
            if re.search(r"[A-Z]", name):
                reasons.append("대문자")
            if re.search(r"\s", name):
                reasons.append("띄어쓰기")
            if "_" in name:
                reasons.append("밑줄(_)")
            if re.search(r"[^\x00-\x7f]", name):
                reasons.append("한글 등 영문이 아닌 글자")
            if not reasons:
                reasons.append("허용되지 않는 기호")
            sug = suggest_filename(name)
            self.add(
                "error",
                full,
                "파일 이름에 쓸 수 없는 글자가 있습니다(%s). 파일 이름은 영문 소문자, 숫자, 하이픈(-)만 씁니다 (글 주소가 됩니다)." % ", ".join(reasons),
                fix=("예: %s" % sug) if sug != "post-name.md" else "영문 소문자로 바꾸세요. 예: 2027-01-supervision-spring.md",
            )
        if name.lower().endswith(".md"):
            self.ids.setdefault(base_noext, []).append(rel)
        if re.match(r"^\d{2,4}-\d{1,2}-\d{1,2}-", name):
            self.add("info", full, "파일 이름이 날짜로 시작합니다. 글 아이디는 파일 이름 전체(%s)가 됩니다." % base_noext)

        # 2. 인코딩
        with open(full, "rb") as fh:
            raw = fh.read()
        bom = raw.startswith(b"\xef\xbb\xbf")
        if bom:
            self.add("error", full, "파일 맨 앞에 BOM(보이지 않는 글자)이 있어 사이트가 글로 인식하지 못합니다.", 1, fix="메모장 대신 GitHub 웹 편집기에서 저장하거나 'UTF-8 (BOM 없음)'으로 저장하세요.")
            raw = raw[3:]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self.add("error", full, "UTF-8 이 아닌 글자가 있습니다. 이대로 올리면 사이트 빌드가 실패할 수 있습니다.", fix="파일을 UTF-8 로 다시 저장하세요.")
            return
        text_n = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text_n.split("\n")

        # 3. front matter 구분선
        first = lines[0] if lines else ""
        if not text_n.strip():
            self.add("error", full, "빈 파일입니다.")
            return
        if first.strip() != "---" or not re.match(r"^---\s*$", first):
            last_nonblank = next((l.strip() for l in reversed(lines) if l.strip()), "")
            if re.match(r"^(`{3,}|~{3,})", first.strip()):
                tail = " 맨 마지막 줄의 '%s' 도 지우세요." % last_nonblank if re.match(r"^(`{3,}|~{3,})\s*$", last_nonblank) else ""
                self.add(
                    "error",
                    full,
                    "첫 줄이 '%s' 입니다. Gemini 답의 코드 상자 표시(백틱 3개)가 함께 복사된 것 같습니다. 이대로는 글로 인식되지 않아 사이트에 나오지 않습니다." % first.strip()[:20],
                    1,
                    fix="맨 첫 줄의 '%s' 줄을 지우세요.%s 파일은 '---' 줄로 시작해야 합니다." % (first.strip()[:20], tail),
                )
            elif first.strip().lower() in ("markdown", "md", "yaml", "코드", "code") and len(lines) > 1 and lines[1].strip() == "---":
                self.add("error", full, "첫 줄에 '%s' 글자가 있습니다. Gemini 화면의 표시 글자가 함께 복사된 것 같습니다." % first.strip(), 1, fix="첫 줄을 지워 '---' 가 1번째 줄이 되게 하세요.")
            elif not first.strip() and any(l.strip() == "---" for l in lines[:5]):
                self.add("error", full, "첫 줄이 비어 있습니다. '---' 는 반드시 1번째 줄에 있어야 합니다.", 1, fix="파일 맨 위의 빈 줄을 지우세요.")
            elif re.match(r"^\s+---\s*$", first):
                self.add("error", full, "'---' 앞에 공백이 있습니다.", 1, fix="줄 맨 앞의 공백을 지우세요.")
            elif re.match(r"^[-\u2014\u2013\u2015\u30fc\uff0d]{1,}\s*$", first.strip()) or first.strip() in ("- - -", "***"):
                self.add("error", full, "첫 줄이 '---'(하이픈 세 개)가 아닙니다: '%s'" % first.strip(), 1, fix="첫 줄에 영문 하이픈 세 개(---)만 쓰세요. 자동 변환된 긴 줄표가 아닌지 확인하세요.")
            else:
                self.add("error", full, "첫 줄이 '---' 가 아닙니다. 글 정보(제목, 날짜 등)를 '---' 두 줄 사이에 넣어야 사이트에 나옵니다.", 1, fix="1번째 줄에 ---, 글 정보, 그 다음 줄에 --- 를 쓰세요.")
            return
        close_idx = None
        for i in range(1, len(lines)):
            if re.match(r"^(---|\.\.\.)\s*$", lines[i]):
                close_idx = i
                break
        if close_idx is None:
            near = [i + 1 for i in range(1, min(len(lines), 15)) if re.match(r"^\s*[-\u2014\u2013]{2,}\s*$", lines[i])]
            msg = (
                "글 정보를 닫는 '---' 줄이 없습니다. 이대로 올리면 글 정보 글자가 본문에 그대로 들어가고 제목이 파일 이름으로 만들어져 "
                "posts.json 에서 빠지며, published: false 도 적용되지 않습니다."
            )
            if near:
                msg += " %d번째 줄이 비슷하지만 정확히 '---' 가 아닙니다." % near[0]
            self.add("error", full, msg, near[0] if near else None, fix="글 정보 끝에 하이픈 세 개(---)만 있는 줄을 넣으세요.")
            return
        fm_lines = lines[1:close_idx]
        body = "\n".join(lines[close_idx + 1:])
        body_start_line = close_idx + 2

        # 4. YAML
        fm_text = "---\n" + "\n".join(fm_lines) + "\n"
        if any("\t" in l for l in fm_lines):
            ln = next(i + 2 for i, l in enumerate(fm_lines) if "\t" in l)
            self.add("error", full, "글 정보에 탭 문자가 있습니다.", ln, fix="탭 대신 공백을 쓰세요.")
        for i, l in enumerate(fm_lines):
            if re.match(r"^[A-Za-z_]+\s*：", l):
                self.add("error", full, "전각 콜론(：)이 쓰였습니다. 영문 콜론(:)이어야 합니다.", i + 2)
            elif re.match(r"^[A-Za-z_]+:\S", l) and not re.match(r"^[A-Za-z_]+:\s*$", l):
                self.add("error", full, "콜론(:) 뒤에 공백이 없습니다: '%s'" % l.strip(), i + 2, fix="'이름: 값' 처럼 콜론 뒤에 한 칸 띄우세요.")
        data, dups, err, eline, efix = load_front_matter_yaml(fm_text)
        if err:
            self.add(
                "error",
                full,
                err + " 이대로 올리면 이 글은 제목 없이 처리되어 사이트에 나오지 않고, 숨김(published: false)도 적용되지 않습니다.",
                eline,
                fix=efix,
            )
            return
        if data is None:
            data = {}
        if not isinstance(data, dict):
            self.add("error", full, "글 정보가 '이름: 값' 형식이 아닙니다.", 2, fix="예: title: \"글 제목\"")
            return
        for i, l in enumerate(fm_lines):
            mh = re.match(r"^([A-Za-z_][\w-]*)\s*:\s+(.*)$", l)
            if not mh:
                continue
            k, v = mh.group(1), mh.group(2)
            if not v or v[0] in "\"'":
                continue
            if v.startswith("#"):
                self.add(
                    "error" if k == "title" else "warning",
                    full,
                    "%s 값이 '#' 으로 시작해 값 전체가 주석으로 사라집니다 (빈 값이 됨)." % k,
                    i + 2,
                    fix='%s: "%s" 처럼 큰따옴표로 감싸세요.' % (k, v.replace('"', "'")),
                )
            elif re.search(r"\s#", v):
                kept = re.split(r"\s#", v, maxsplit=1)[0].rstrip()
                self.add(
                    "warning",
                    full,
                    "%s 값의 '#' 뒤가 주석으로 사라져 '%s' 까지만 남습니다." % (k, kept),
                    i + 2,
                    fix='%s: "%s" 처럼 값 전체를 큰따옴표로 감싸세요.' % (k, v.replace('"', "'")),
                )
        for key, ln in dups:
            self.add("warning", full, "'%s' 가 두 번 있습니다. 마지막 값만 쓰입니다." % key, ln, fix="하나만 남기세요.")

        # 5. 항목별 검사
        for key in data:
            if key in KNOWN_KEYS or key in EXTRA_OK_KEYS:
                continue
            ks = str(key)
            close = difflib.get_close_matches(ks.lower().replace("-", "_"), KNOWN_KEYS, n=1, cutoff=0.6)
            alias = {"applyurl": "apply_url", "apply-url": "apply_url", "applyUrl": "apply_url", "제목": "title", "날짜": "date", "상태": "status", "요약": "summary"}
            sug = alias.get(ks) or alias.get(ks.lower()) or (close[0] if close else None)
            self.add(
                "warning",
                full,
                "알 수 없는 항목 '%s' 입니다. 사이트에서 쓰이지 않습니다." % ks,
                key_line(fm_lines, ks),
                fix=("'%s' 의 오타가 아닌지 확인하세요." % sug) if sug else None,
            )

        # title
        title = data.get("title")
        tl = key_line(fm_lines, "title")
        if "title" not in data:
            self.add("error", full, "title(제목)이 없습니다. 이 글은 posts.json 에서 빠져 사이트에 나오지 않습니다.", 2, fix='title: "글 제목" 줄을 넣으세요.')
        elif title is None or (isinstance(title, str) and not title.strip()):
            self.add("error", full, "title(제목)이 비어 있습니다. 이 글은 posts.json 에서 빠져 사이트에 나오지 않습니다.", tl, fix='title: "글 제목" 처럼 제목을 쓰세요.')
        elif isinstance(title, str) and title == auto_title_for(name):
            self.add(
                "warning",
                full,
                "제목 \"%s\" 이 파일 이름으로 만든 자동 제목과 같아 posts.json 에서 빠지고 사이트에 나오지 않습니다." % title,
                tl,
                fix="제목을 바꾸세요 (한글 제목 권장).",
            )
        elif not isinstance(title, str):
            self.add("warning", full, "title 이 글자가 아닌 값(%s)으로 읽힙니다." % type(title).__name__, tl, fix='제목을 큰따옴표로 감싸세요. 예: title: "2027"')

        # date
        dl = key_line(fm_lines, "date")
        if "date" not in data and re.match(r"^\d{2,4}-\d{1,2}-\d{1,2}-", name):
            self.add("info", full, "date 가 없어 파일 이름의 날짜가 글 날짜로 쓰입니다.", 2)
        elif "date" not in data:
            self.add("warning", full, "date(날짜)가 없습니다. 목록에서 날짜가 비고 순서가 맨 아래로 갑니다.", 2, fix="date: 2027-01-05 처럼 넣으세요.")
        else:
            dv = data.get("date")
            raw_line = fm_lines[dl - 2] if dl else ""
            raw_val = raw_line.split(":", 1)[1].strip() if ":" in raw_line else ""
            raw_val_unq = raw_val.strip("\"'")
            if dv is None or (isinstance(dv, str) and not dv.strip()):
                self.add("error", full, "date 가 비어 있습니다. 이대로 올리면 사이트 빌드 전체가 실패합니다.", dl, fix="date: 2027-01-05 처럼 날짜를 쓰거나 date 줄을 지우세요.")
            elif isinstance(dv, dt.datetime):
                self.add("info", full, "date 에 시간까지 들어 있습니다. 날짜만(YYYY-MM-DD) 쓰는 것을 권합니다.", dl)
            elif isinstance(dv, dt.date):
                pass
            elif isinstance(dv, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", dv.strip()):
                try:
                    dt.date.fromisoformat(dv.strip())
                except ValueError:
                    try:
                        moved = jb.ruby_time_parse(dv.strip(), self.cfg_tz).strftime("%Y-%m-%d")
                        self.add("error", full, "달력에 없는 날짜입니다: %s. 이대로 올리면 사이트에는 %s 로 바뀌어 나옵니다." % (dv.strip(), moved), dl, fix="달력에 있는 날짜를 쓰세요.")
                    except ValueError:
                        self.add("error", full, "없는 날짜입니다: %s. 이대로 올리면 사이트 빌드 전체가 실패합니다(사이트는 직전 버전 유지)." % dv.strip(), dl, fix="달력에 있는 날짜를 쓰세요. 예: date: 2027-01-05")
            else:
                ok_for_jekyll = True
                try:
                    jb.ruby_time_parse(jb.rstr(dv), self.cfg_tz)
                except (ValueError, OverflowError):
                    ok_for_jekyll = False
                if ok_for_jekyll:
                    read_as = jb.ruby_time_parse(jb.rstr(dv), self.cfg_tz).strftime("%Y-%m-%d")
                    self.add(
                        "warning",
                        full,
                        "날짜 형식은 YYYY-MM-DD 입니다 (지금: %s). 사이트는 %s 로 읽지만 형식을 맞춰 주세요." % (raw_val_unq or jb.rstr(dv), read_as),
                        dl,
                        fix="예: date: %s (월, 일은 두 자리)" % read_as,
                    )
                else:
                    self.add(
                        "error",
                        full,
                        "날짜를 해석할 수 없습니다 (지금: %s). 이대로 올리면 사이트 빌드 전체가 실패합니다." % (raw_val_unq or jb.rstr(dv)),
                        dl,
                        fix="예: date: 2027-01-05",
                    )
        m = re.match(r"^(\d{2,4}-\d{1,2}-\d{1,2})-", name)
        if m and isinstance(data.get("date"), dt.date):
            fd = m.group(1)
            dd = data["date"].date() if isinstance(data["date"], dt.datetime) else data["date"]
            try:
                y, mo, d = (int(x) for x in fd.split("-"))
                if dt.date(y, mo, d) != dd:
                    self.add("warning", full, "파일 이름의 날짜(%s)와 date(%s)가 다릅니다. date 값이 쓰입니다." % (fd, dd.isoformat()), dl)
            except ValueError:
                self.add("error", full, "파일 이름의 날짜(%s)가 없는 날짜입니다." % fd)

        # status
        if "status" in data:
            st = data.get("status")
            sl = key_line(fm_lines, "status")
            if st is None or st == "":
                pass
            elif not isinstance(st, str):
                self.add("error", full, "status 값이 올바르지 않습니다: %s" % jb.rstr(st), sl, fix="open, always, closed 중 하나를 쓰거나 비워 두세요.")
            elif st not in STATUS_ALLOWED:
                hint = st.strip().lower() if st.strip().lower() in STATUS_ALLOWED else STATUS_HINTS.get(st.strip())
                if not hint:
                    close = difflib.get_close_matches(st.strip().lower(), list(STATUS_ALLOWED), n=1, cutoff=0.5)
                    hint = close[0] if close else None
                self.add(
                    "error",
                    full,
                    "status 값 '%s' 는 쓸 수 없습니다. 허용: open(모집중), always(상시 신청), closed(마감), 빈 값(표시 없음)." % st,
                    sl,
                    fix=("status: %s 로 바꾸세요." % hint) if hint else None,
                )

        # apply
        if "apply" in data:
            ap = data.get("apply")
            al = key_line(fm_lines, "apply")
            raw_line = fm_lines[al - 2] if al else ""
            raw_val = raw_line.split(":", 1)[1].strip() if ":" in raw_line else ""
            if isinstance(ap, bool):
                if raw_val.lower() not in ("true", "false"):
                    self.add("info", full, "apply 값 '%s' 는 %s 로 처리됩니다. true 나 false 로 쓰는 것을 권합니다." % (raw_val, "true" if ap else "false"), al)
            elif ap is None:
                self.add("warning", full, "apply 가 비어 있습니다. false 로 처리됩니다.", al, fix="apply: true 또는 apply: false")
            else:
                self.add(
                    "error",
                    full,
                    "apply 는 true 또는 false 여야 합니다 (지금: %s)." % raw_val,
                    al,
                    fix="따옴표 없이 apply: true 또는 apply: false 로 쓰세요.",
                )

        # apply_url
        if "apply_url" in data:
            au = data.get("apply_url")
            ul = key_line(fm_lines, "apply_url")
            if au is None or au == "":
                pass
            elif not isinstance(au, str):
                self.add("error", full, "apply_url 은 https 로 시작하는 주소이거나 빈 값이어야 합니다.", ul, fix='apply_url: "https://..."')
            elif not au.startswith("https://"):
                if au.startswith("http://"):
                    self.add("error", full, "apply_url 이 http 로 시작합니다. https 주소만 버튼으로 표시됩니다.", ul, fix="https:// 로 시작하는 주소를 쓰세요.")
                else:
                    self.add("error", full, "apply_url 은 https:// 로 시작해야 합니다 (지금: %s)." % au, ul, fix='apply_url: "https://forms.gle/..." 처럼 전체 주소를 쓰세요.')
            elif re.search(r"\s", au):
                self.add("error", full, "apply_url 에 공백이 있습니다.", ul)
            elif data.get("apply") is not True:
                self.add("warning", full, "apply_url 이 있지만 apply 가 true 가 아닙니다.", ul, fix="신청을 받는 글이면 apply: true 로 바꾸세요.")

        # published
        if "published" in data:
            pv = data.get("published")
            pl = key_line(fm_lines, "published")
            if pv is False:
                self.add("info", full, "published: false 라서 사이트에 나오지 않습니다(숨김).", pl)
            elif pv is True:
                pass
            else:
                raw_line = fm_lines[pl - 2] if pl else ""
                raw_val = raw_line.split(":", 1)[1].strip() if ":" in raw_line else jb.rstr(pv)
                self.add(
                    "error",
                    full,
                    "published 는 true 또는 false 여야 합니다 (지금: %s). 따옴표가 있으면 숨김이 적용되지 않습니다." % raw_val,
                    pl,
                    fix="따옴표 없이 published: false 로 쓰세요.",
                )
        if "example" in data and not isinstance(data.get("example"), bool):
            self.add("warning", full, "example 은 true 또는 false 여야 합니다.", key_line(fm_lines, "example"))

        # summary
        sm = data.get("summary")
        if "summary" not in data or sm is None or (isinstance(sm, str) and not sm.strip()):
            self.add("warning", full, "summary(목록에 보일 소개)가 비어 있습니다.", key_line(fm_lines, "summary"), fix='summary: "한두 줄 소개"')
        elif not isinstance(sm, str):
            self.add("warning", full, "summary 가 글자가 아닌 값으로 읽힙니다.", key_line(fm_lines, "summary"), fix="큰따옴표로 감싸세요.")

        # 사이트 문구 규칙 (가운데점, 엠대시)
        for key in ("title", "summary"):
            v = data.get(key)
            if isinstance(v, str) and (MIDDLE_DOT in v or EM_DASH in v):
                self.add("warning", full, "%s 에 가운데점(U+00B7) 또는 긴 줄표(U+2014)가 있습니다. 사이트 문구 규칙상 쉼표나 괄호로 바꾸세요." % key, key_line(fm_lines, key))

        # 6. 본문
        self.check_body(full, body, body_start_line)

    # ------------------------------------------------------------------
    def check_body(self, full, body, start):
        if not body.strip():
            self.add("warning", full, "본문이 비어 있습니다. 글 상세 화면에 내용이 없습니다.", start)
            return
        lines = body.split("\n")
        fence = None
        prev = ""
        joined = 0
        dash_lines, liquid_err, liquid_warn = [], [], []
        for i, ln in enumerate(lines):
            no = start + i
            fm = re.match(r"^ {0,3}(`{3,}|~{3,})", ln)
            if fence:
                if fm and fm.group(1)[0] == fence[0]:
                    fence = None
                prev = ""
                continue
            if fm:
                fence = fm.group(1)
                prev = ""
                continue
            s = ln.strip()
            code_free = re.sub(r"`[^`]*`", "", ln)
            if re.search(r"(?<![-|:])--(?![-|:])|(?<![-|:])---(?![-|:])", code_free) and not re.match(r"^\s*([-*_]\s*){3,}$", ln) and not re.match(r"^\s*\|?[\s:|-]+\|?\s*$", ln):
                dash_lines.append(no)
            if MIDDLE_DOT in ln or EM_DASH in ln:
                self.add("warning", full, "본문에 가운데점(U+00B7) 또는 긴 줄표(U+2014)가 있습니다. 사이트 문구 규칙상 쉼표나 괄호로 바꾸세요.", no)
            if re.match(r"^#{1,6}[^#\s]", ln):
                self.add("warning", full, "제목 표시(#) 뒤에 공백이 없어 제목으로 보이지 않습니다.", no, fix="'## 제목' 처럼 # 뒤에 한 칸 띄우세요.")
            if re.match(r"^\s{0,3}[-=]{3,}\s*$", ln) and prev.strip() and not prev.lstrip().startswith(("|", "#", "-", "*", "+")):
                self.add("warning", full, "바로 윗줄 글자가 큰 제목으로 바뀝니다 (윗줄 바로 아래의 --- 또는 ===).", no, fix="구분선을 넣으려면 --- 위에 빈 줄을 하나 두세요.")
            if re.match(r"^\s{0,3}\|.*\|", ln) and prev.strip() and not re.match(r"^\s{0,3}\|", prev):
                self.add("warning", full, "표 바로 위에 빈 줄이 없어 표가 글자 그대로 보입니다.", no, fix="표 위에 빈 줄을 하나 넣으세요.")
            if re.match(r"^\s{0,3}\d+\)[ \t]", ln):
                self.add("info", full, "'1)' 형식은 번호 목록이 되지 않습니다. 빈 줄 없이 이어진 줄은 한 문단으로 붙습니다.", no, fix="번호 목록은 '1. ' 형식을 쓰세요.")
            elif re.match(r"^\s{0,3}(\d+)\.[ \t]", ln):
                n = int(re.match(r"^\s{0,3}(\d+)", ln).group(1))
                if n > 31 or (prev.strip() and not re.match(r"^\s{0,3}\d+\.[ \t]", prev) and n != 1):
                    self.add("info", full, "'%d.' 로 시작하는 줄은 번호 목록이 되어 1부터 다시 번호가 매겨집니다." % n, no, fix="숫자로 시작하는 문장이면 '%d\\.' 처럼 점 앞에 역슬래시를 넣으세요." % n)
            if s.startswith(": ") and prev.strip():
                self.add("info", full, "콜론으로 시작하는 줄은 윗줄과 함께 '용어 설명' 목록으로 바뀝니다.", no)
            if re.search(r"(?<![(<\[\"'])https?://[^\s)>\]]+", code_free) and not re.search(r"\]\(https?://|<https?://", code_free):
                self.add("info", full, "주소만 쓰면 사이트에서 눌리는 링크가 되지 않습니다.", no, fix="[보일 글자](https://주소) 또는 <https://주소> 형식으로 쓰세요.")
            for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)", code_free):
                target = m.group(1)
                if not re.match(r"^(https?:)?//", target):
                    local = os.path.join(self.src, target.lstrip("/"))
                    if not os.path.exists(local):
                        self.add("warning", full, "이미지 파일을 찾을 수 없습니다: %s" % target, no, fix="저장소에 올린 이미지 경로(예: assets/images/파일.jpg)를 확인하세요.")
            if re.search(r"<\s*(script|iframe|style|form|object|embed)\b", ln, re.I):
                self.add("warning", full, "본문의 <script>, <iframe> 같은 태그는 화면에서 제거됩니다.", no)
            if s and prev.strip() and not re.match(r"^\s*([-*+]|\d+\.|\||#|>)", ln) and not re.match(r"^\s*([-*+]|\d+\.|\||#|>)", prev) and not prev.endswith("  "):
                joined += 1
            prev = ln
        # Liquid 는 마크다운 코드 블록을 모르므로 본문 전체를 본다 ({% raw %} 안만 빼고)
        syntax_lines = set()
        for ln_no, why in jb.liquid4_syntax_problems(body):
            syntax_lines.add(start + ln_no - 1)
            self.add(
                "error",
                full,
                "본문의 %s. 이대로 올리면 사이트 빌드 전체가 실패합니다(사이트는 직전 버전 유지)." % why,
                start + ln_no - 1,
                fix="괄호를 닫거나, 그 부분을 {% raw %} 와 {% endraw %} 로 감싸세요.",
            )
        no_raw = re.sub(r"\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}", lambda m: "\n" * m.group(0).count("\n"), body, flags=re.S)
        for i, ln in enumerate(no_raw.split("\n")):
            if start + i in syntax_lines:
                continue
            if "{%" in ln:
                liquid_err.append(start + i)
            elif "{{" in ln:
                liquid_warn.append(start + i)
        if liquid_err:
            self.add(
                "error",
                full,
                "본문에 '{%' 가 있습니다. 사이트 빌드가 이 글자를 명령으로 해석해 실패할 수 있습니다.",
                liquid_err[0],
                fix="그 부분을 {% raw %} 와 {% endraw %} 로 감싸거나 다른 글자로 바꾸세요.",
            )
        if liquid_warn:
            self.add(
                "warning",
                full,
                "본문에 '{{' 가 있습니다. 사이트 빌드가 이 부분을 명령으로 해석해 글자가 사라질 수 있습니다.",
                liquid_warn[0],
                fix="그 부분을 {% raw %} 와 {% endraw %} 로 감싸세요.",
            )
        nd, md = self.typo_syms.get("ndash", "\u2013"), self.typo_syms.get("mdash", "\u2014")
        if dash_lines and (nd != "--" or md != "---"):
            # 사이트 설정이 -- 와 --- 를 글자 그대로 두면(SV1-06) 경고하지 않는다
            def shown(v):
                return "".join("U+%04X" % ord(c) if ord(c) > 0x7E else c for c in v)
            self.add(
                "warning",
                full,
                "문장 안의 -- 는 사이트에서 '%s', --- 는 '%s' 로 바뀝니다 (%d곳)." % (shown(nd), shown(md), len(dash_lines)),
                dash_lines[0],
                fix="기간은 물결표(~)나 '부터, 까지', 구분은 쉼표나 괄호를 쓰세요.",
            )
        if joined:
            self.add(
                "info",
                full,
                "빈 줄 없이 이어진 줄이 %d곳 있습니다. 화면에서는 한 문단으로 이어 붙습니다." % joined,
                fix="문단을 나누려면 줄 사이에 빈 줄을 넣으세요.",
            )


LABEL = {"error": "오류", "warning": "경고", "info": "참고"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="글 파일 검사기 (_counseling, _supervision)")
    ap.add_argument("paths", nargs="*", help="검사할 파일이나 폴더 (없으면 두 글 폴더 전체)")
    ap.add_argument("--src", default=DEFAULT_SRC, help="사이트 폴더 (기본: %(default)s)")
    ap.add_argument("--strict", action="store_true", help="경고도 실패로 처리")
    ap.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력")
    ap.add_argument("--quiet", action="store_true", help="참고 메시지 숨김")
    args = ap.parse_args(argv)
    ck = Checker(args.src)
    ck.run(args.paths)
    errors = [i for i in ck.issues if i.level == "error"]
    warns = [i for i in ck.issues if i.level == "warning"]
    code = 1 if errors or (args.strict and warns) else 0
    if args.json:
        print(json.dumps({"exit_code": code, "checked": ck.checked, "issues": [i.as_dict() for i in ck.issues]}, ensure_ascii=False, indent=2))
        return code
    order = {"error": 0, "warning": 1, "info": 2}
    by_file: dict[str, list[Issue]] = {}
    for it in ck.issues:
        by_file.setdefault(it.path, []).append(it)
    for path in sorted(by_file):
        items = [i for i in by_file[path] if not (args.quiet and i.level == "info")]
        if not items:
            continue
        print(jb.safe_text(path))
        for it in sorted(items, key=lambda i: (order[i.level], i.line or 0)):
            where = (" %d번째 줄" % it.line) if it.line else ""
            print(jb.safe_text("  [%s]%s %s" % (LABEL[it.level], where, it.message)))
            if it.fix:
                print(jb.safe_text("         고치는 방법: %s" % it.fix))
    print("검사한 파일 %d개: 오류 %d개, 경고 %d개 -> %s" % (ck.checked, len(errors), len(warns), "실패" if code else "통과"))
    return code


if __name__ == "__main__":
    sys.exit(main())
