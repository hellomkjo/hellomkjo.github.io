(function () {
  "use strict";

  /* 사이트 설정: 카테고리 소개 문구, 연락처 */
  var SITE = "심리상담센터 안녕";
  /* 홈 화면 문서 제목은 index.html 의 <title> 그대로 */
  var HOME_TITLE = document.title || SITE;
  var CONTACT = { phone: "010-2960-4318", email: "peacefulmind.hello@gmail.com" };
  var CATS = {
    counseling: {
      name: "심리상담",
      intro: "나 자신과 관계, 감정의 어려움을 함께 살펴보는 1:1 심리상담입니다. 상담 진행 방식과 신청 방법을 안내합니다."
    },
    supervision: {
      name: "수퍼비전",
      intro: "상담심리사 수련생과 현장 상담자를 위한 수퍼비전입니다. 진행 방식, 준비 자료, 신청 방법을 안내합니다."
    }
  };
  var STATUS = {
    open: { label: "모집중", cls: "st-open" },
    always: { label: "상시 신청", cls: "st-always" },
    closed: { label: "마감", cls: "st-closed" }
  };
  var HOME_SECTIONS = ["about", "programs", "career", "contact"];

  var POSTS_URL = "posts.json";
  /* 본문 HTML 정리 규칙: 페이지 전체에 영향을 주는 style 태그와 style 속성(화면 덮기), 입력 양식,
     화면 요소와 겹칠 수 있는 id, name 은 뺀다 */
  var PURIFY_OPTS = {
    FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select"],
    FORBID_ATTR: ["id", "name", "style"]
  };

  var posts = null;
  var loadFailed = false;
  var filters = {};
  var currentView = null;
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  var $ = function (id) { return document.getElementById(id); };
  var views = { home: $("view-home"), list: $("view-list"), post: $("view-post") };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function hasOwn(obj, key) { return typeof key === "string" && Object.prototype.hasOwnProperty.call(obj, key); }
  function fmtDate(s) { return s ? String(s).replace(/-/g, ".") : ""; }
  /* 글 주소. 한글 등은 퍼센트 인코딩해서 넣고, 읽을 때 decodeHash 로 되돌린다 */
  function postHref(id) { return "#post-" + encodeURIComponent(id); }
  function decodeHash(s) {
    var h = String(s || "").replace(/^#/, "");
    try { return decodeURIComponent(h); } catch (e) { return h; }
  }
  function statusPill(st) {
    if (!hasOwn(STATUS, st)) return null;
    return el("span", "status " + STATUS[st].cls, STATUS[st].label);
  }
  function arrowIcon() {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 18 18");
    svg.setAttribute("aria-hidden", "true");
    var p = document.createElementNS(ns, "path");
    p.setAttribute("class", "ic");
    p.setAttribute("d", "M4 9 h10 M10 5 l4 4 -4 4");
    svg.appendChild(p);
    return svg;
  }
  function byCat(cat) { return (posts || []).filter(function (p) { return p.category === cat; }); }

  function showView(name, navKey) {
    Object.keys(views).forEach(function (k) { views[k].hidden = k !== name; });
    /* 현재 위치 표시: 헤더 안에서 data-nav 가 붙은 요소 전체 (메뉴 링크와 "문의하기" 버튼) */
    document.querySelectorAll(".site-header [data-nav]").forEach(function (a) {
      if (a.getAttribute("data-nav") === navKey) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    var changed = currentView !== name;
    currentView = name;
    return changed;
  }
  /* 스크롤 위치: 브라우저 자동 복원 대신 앱이 직접 맡는다 (뒤로 가기 때 맨 위로 튀는 문제 방지).
     앱 안 # 링크를 누르기 직전에 현재 기록에 위치를 저장하고, 뒤로, 앞으로 가기로 그 기록에 오면 화면을 그린 뒤 되돌린다. */
  try { if ("scrollRestoration" in history) history.scrollRestoration = "manual"; } catch (e) { /* ignore */ }
  function jumpTo(y) {
    /* CSS 의 부드러운 스크롤과 관계없이 바로 이동 */
    try { window.scrollTo({ top: y, left: 0, behavior: "instant" }); } catch (e) { window.scrollTo(0, y); }
  }
  function saveScroll() {
    try { history.replaceState({ y: Math.round(window.scrollY || window.pageYOffset || 0) }, ""); } catch (e) { /* ignore */ }
  }
  function savedScroll() {
    var s = history.state;
    return s && typeof s.y === "number" && isFinite(s.y) ? s.y : null;
  }
  var restoreY = null; /* 이번 화면 그리기에서 되돌릴 위치 (없으면 null) */
  function restoreOr(fallback) {
    var y = restoreY;
    if (y == null) { if (fallback) fallback(); return; }
    jumpTo(y);
    requestAnimationFrame(function () { jumpTo(y); });
  }
  function focusHeading(node) {
    jumpTo(0);
    try { node.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
    restoreOr(null);
  }

  /* 홈 */
  function renderRecent(cat) {
    var ul = $("recent-" + cat);
    ul.textContent = "";
    if (posts === null) { ul.appendChild(el("li", "muted-line", "글을 불러오는 중입니다")); return; }
    var list = byCat(cat).slice(0, 2);
    if (!list.length) { ul.appendChild(el("li", "muted-line", loadFailed ? "글을 불러오지 못했습니다" : "안내 글을 준비하고 있습니다")); return; }
    list.forEach(function (p) {
      var li = el("li");
      var a = el("a");
      a.href = postHref(p.id);
      var pill = statusPill(p.status);
      if (pill) a.appendChild(pill);
      a.appendChild(el("span", "recent-title", p.title));
      li.appendChild(a);
      ul.appendChild(li);
    });
  }
  function showHome(section) {
    var changed = showView("home", HOME_SECTIONS.indexOf(section) >= 0 ? section : null);
    document.title = HOME_TITLE;
    renderRecent("counseling");
    renderRecent("supervision");
    var target = section && HOME_SECTIONS.indexOf(section) >= 0 ? $(section) : null;
    var y = restoreY;
    requestAnimationFrame(function () {
      if (y != null) jumpTo(y);
      else if (target) {
        var instant = changed || reduceMotion;
        try { target.scrollIntoView({ behavior: instant ? "instant" : "smooth", block: "start" }); }
        catch (e) { target.scrollIntoView(true); }
      }
      else if (changed || section === "home") jumpTo(0);
    });
  }

  /* 글 목록 */
  function showList(cat) {
    showView("list", cat);
    var info = CATS[cat];
    document.title = info.name + " | " + SITE;
    $("list-crumb").textContent = info.name;
    $("list-title").textContent = info.name;
    $("list-intro").textContent = info.intro;
    renderList(cat);
    focusHeading($("list-title"));
  }
  function renderList(cat) {
    var ul = $("post-list"), chips = $("list-chips"), count = $("list-count");
    ul.textContent = ""; chips.textContent = ""; count.textContent = "";
    if (posts === null) { ul.appendChild(el("li", "state", "글을 불러오는 중입니다")); return; }
    if (loadFailed) { ul.appendChild(el("li", "state", "글 목록을 불러오지 못했습니다. 잠시 후 새로고침해 주세요.")); return; }
    var all = byCat(cat);
    var present = Object.keys(STATUS).filter(function (s) { return all.some(function (p) { return p.status === s; }); });
    var active = filters[cat] || "all";
    if (present.length > 0) {
      [["all", "전체"]].concat(present.map(function (s) { return [s, STATUS[s].label]; })).forEach(function (pair) {
        var b = el("button", "chip", pair[1]);
        b.type = "button";
        b.setAttribute("aria-pressed", String(active === pair[0]));
        b.addEventListener("click", function () { filters[cat] = pair[0]; renderList(cat); });
        chips.appendChild(b);
      });
    }
    var list = active === "all" ? all : all.filter(function (p) { return p.status === active; });
    if (!all.length) { ul.appendChild(el("li", "state", "안내 글을 준비하고 있습니다. 궁금한 점은 전화나 이메일로 문의해 주세요.")); return; }
    count.textContent = "글 " + list.length + "개";
    if (!list.length) { ul.appendChild(el("li", "state", "해당하는 글이 없습니다.")); return; }
    list.forEach(function (p) {
      var li = el("li");
      var a = el("a", "post-link");
      a.href = postHref(p.id);
      var main = el("div", "pi-main");
      var meta = el("div", "pi-meta");
      var pill = statusPill(p.status);
      if (pill) meta.appendChild(pill);
      if (p.example) meta.appendChild(el("span", "tag-example", "예시 글"));
      if (meta.childNodes.length) main.appendChild(meta);
      main.appendChild(el("h2", "pi-title", p.title));
      if (p.summary) main.appendChild(el("p", "pi-summary", p.summary));
      var side = el("div", "pi-side");
      side.appendChild(el("time", "", fmtDate(p.date)));
      side.appendChild(arrowIcon());
      a.appendChild(main);
      a.appendChild(side);
      li.appendChild(a);
      ul.appendChild(li);
    });
  }

  /* 글 상세 */
  function contactRow(label, value, idSuffix, copyName) {
    var row = el("div", "aside-row");
    row.appendChild(el("span", "label", label));
    var line = el("div", "line");
    /* 값은 바로 걸거나 메일을 쓸 수 있는 링크 (전화는 숫자와 + 만 남김) */
    var v = el("a", "val");
    v.id = "aside-" + idSuffix;
    var at = value.indexOf("@");
    v.href = at > 0 ? "mailto:" + value : "tel:" + value.replace(/[^0-9+]/g, "");
    if (at > 0) {
      v.appendChild(document.createTextNode(value.slice(0, at + 1)));
      v.appendChild(document.createElement("wbr"));
      v.appendChild(document.createTextNode(value.slice(at + 1)));
    } else {
      v.textContent = value;
    }
    var b = el("button", "copy-btn", "복사");
    b.type = "button";
    if (copyName) b.setAttribute("aria-label", copyName);
    b.setAttribute("data-copy", value);
    b.setAttribute("data-select", v.id);
    line.appendChild(v);
    line.appendChild(b);
    row.appendChild(line);
    return row;
  }
  function renderAside(p) {
    var box = $("post-aside");
    box.textContent = "";
    box.appendChild(el("h2", "", p.apply ? "신청 및 문의" : "문의"));
    var pill = statusPill(p.status);
    if (pill) { var w = el("div"); w.appendChild(pill); box.appendChild(w); }
    box.appendChild(el("p", "", p.apply ? "아래 연락처로 신청해 주세요." : "궁금한 점은 아래 연락처로 문의해 주세요."));
    box.appendChild(contactRow("전화", CONTACT.phone, "phone", "전화번호 복사"));
    box.appendChild(contactRow("이메일", CONTACT.email, "email", "이메일 주소 복사"));
    if (p.apply && /^https:\/\//.test(p.applyUrl || "")) {
      var go = el("a", "btn btn-primary btn-block", "신청서 작성하기");
      go.href = p.applyUrl; go.target = "_blank"; go.rel = "noopener";
      box.appendChild(go);
    }
    var back = el("a", "btn btn-ghost btn-block", CATS[p.category].name + " 목록으로");
    back.href = "#" + p.category;
    box.appendChild(back);
  }
  /* 본문: posts.json 의 html 을 DOMPurify 로 정리해 넣는다. DOMPurify 가 없으면 HTML 을 넣지 않고 글자만 보여 준다 */
  function htmlToText(html) {
    var text = "";
    try {
      var doc = new DOMParser().parseFromString(html, "text/html");
      doc.querySelectorAll("script, style, template, noscript").forEach(function (n) { n.remove(); });
      text = doc.body.textContent || "";
    } catch (e) { text = ""; }
    return text.replace(/[ \t]+\n/g, "\n").replace(/\n[ \t]+/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  }
  function renderBody(html, target) {
    var purify = window.DOMPurify;
    if (purify && purify.isSupported && typeof purify.sanitize === "function") {
      target.innerHTML = purify.sanitize(html, PURIFY_OPTS);
      target.classList.remove("plain");
      /* 페이지 제목(h1)이 하나만 남도록 본문의 h1 은 h2 로 바꾼다 (속성과 내용 유지) */
      target.querySelectorAll("h1").forEach(function (h) {
        var h2 = document.createElement("h2");
        for (var i = 0; i < h.attributes.length; i++) h2.setAttribute(h.attributes[i].name, h.attributes[i].value);
        while (h.firstChild) h2.appendChild(h.firstChild);
        h.parentNode.replaceChild(h2, h);
      });
      target.querySelectorAll("table").forEach(function (t) {
        var wrap = el("div", "table-wrap");
        t.parentNode.insertBefore(wrap, t);
        wrap.appendChild(t);
      });
      target.querySelectorAll('a[href^="http"]').forEach(function (a) { a.target = "_blank"; a.rel = "noopener"; });
    } else {
      target.textContent = htmlToText(html);
      target.classList.add("plain");
    }
  }
  function renderPostNav(p) {
    var nav = $("post-nav");
    nav.textContent = "";
    var list = byCat(p.category);
    var i = list.indexOf(p);
    var older = list[i + 1], newer = list[i - 1];
    function link(post, dir, cls) {
      var a = el("a", cls);
      a.href = postHref(post.id);
      a.appendChild(el("span", "dir", dir));
      a.appendChild(el("span", "t", post.title));
      return a;
    }
    if (older) nav.appendChild(link(older, "이전 글", "prev"));
    if (newer) nav.appendChild(link(newer, "다음 글", "next"));
  }
  /* 상세 화면 이동 경로의 분류 링크와 그 앞 구분자 보이기, 숨기기 (없는 글 화면에서는 "홈" 만) */
  function setCrumb(cat) {
    var crumb = $("post-crumb");
    if (!crumb) return;
    var sep = crumb.previousElementSibling;
    var show = !!cat;
    crumb.hidden = !show;
    if (sep && sep.classList.contains("sep")) sep.hidden = !show;
    crumb.textContent = show ? CATS[cat].name : "";
    crumb.href = "#" + (show ? cat : "home");
  }
  function showPost(id) {
    showView("post", null);
    var body = $("post-body");
    var p = (posts || []).filter(function (x) { return x.id === id; })[0];
    if (!p) {
      $("post-tags").textContent = ""; $("post-meta").textContent = ""; $("post-nav").textContent = "";
      $("post-aside").textContent = ""; $("post-notice").hidden = true;
      setCrumb(null);
      body.classList.remove("plain");
      if (posts === null) {
        $("post-title").textContent = "글을 불러오는 중입니다";
        body.textContent = "";
      } else if (loadFailed) {
        $("post-title").textContent = "글을 불러오지 못했습니다";
        body.textContent = "잠시 후 새로고침해 주세요.";
      } else {
        $("post-title").textContent = "글을 찾을 수 없습니다";
        body.textContent = "주소가 바뀌었거나 삭제된 글입니다. 메뉴에서 다시 찾아 주세요.";
      }
      document.title = SITE;
      focusHeading($("post-title"));
      return;
    }
    showView("post", p.category);
    var cat = CATS[p.category];
    document.title = p.title + " | " + SITE;
    setCrumb(p.category);
    var tags = $("post-tags");
    tags.textContent = "";
    var pill = statusPill(p.status);
    if (pill) tags.appendChild(pill);
    if (p.example) tags.appendChild(el("span", "tag-example", "예시 글"));
    $("post-title").textContent = p.title;
    var meta = $("post-meta");
    meta.textContent = "";
    meta.appendChild(el("span", "", cat.name));
    meta.appendChild(el("time", "", fmtDate(p.date)));
    $("post-notice").hidden = !p.example;
    renderAside(p);
    renderPostNav(p);
    renderBody(p.html, body);
    focusHeading($("post-title"));
  }

  /* 라우팅: #counseling, #supervision, #post-글아이디, 그 외는 홈. 퍼센트 인코딩된 주소(한글 아이디 등)도 풀어서 비교 */
  function focusMain() {
    var main = $("main");
    if (main) { try { main.focus(); } catch (e) { /* ignore */ } }
  }
  /* fresh 가 true 면 같은 주소를 다시 누른 새 이동 (저장된 위치를 쓰지 않음) */
  function route(fresh) {
    restoreY = fresh === true ? null : savedScroll();
    var h = decodeHash(location.hash);
    /* #main 은 건너뛰기 링크 대상. 이미 화면이 있으면 바꾸지 않고 본문으로 포커스만 옮긴다 */
    if (h === "main" && currentView) return focusMain();
    if (h.indexOf("post-") === 0) return showPost(h.slice(5));
    if (hasOwn(CATS, h)) return showList(h);
    return showHome(h);
  }
  window.addEventListener("hashchange", function () { route(false); });
  /* 건너뛰기 링크: 주소를 바꾸지 않고 본문(#main)으로 포커스 이동 */
  var skip = document.querySelector(".skip-link");
  if (skip) skip.addEventListener("click", function (e) {
    e.preventDefault();
    focusMain();
  });
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented) return;
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (!a) return;
    if (decodeHash(a.getAttribute("href")) === decodeHash(location.hash)) { e.preventDefault(); route(true); return; }
    /* 다른 화면으로 가기 직전: 지금 기록에 스크롤 위치 저장 (뒤로 가기 때 되돌림) */
    saveScroll();
  });

  /* 복사 버튼 */
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-copy]");
    if (!btn) return;
    var label = btn.getAttribute("data-label") || btn.textContent;
    btn.setAttribute("data-label", label);
    function show(msg) {
      btn.textContent = msg;
      setTimeout(function () { btn.textContent = label; }, 1800);
      /* 화면 낭독기 알림 (#sr-status). 같은 문구도 다시 읽히도록 비운 뒤 채운다 */
      var live = $("sr-status");
      if (live) {
        live.textContent = "";
        setTimeout(function () {
          live.textContent = msg === "복사됨" ? "복사했습니다" : "글자를 선택했습니다. 직접 복사해 주세요";
        }, 50);
      }
    }
    function selectText() {
      var t = document.getElementById(btn.getAttribute("data-select"));
      if (t) {
        var range = document.createRange();
        range.selectNodeContents(t);
        var sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
      }
      show("선택됨");
    }
    var text = btn.getAttribute("data-copy");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { show("복사됨"); }, selectText);
    } else { selectText(); }
  });

  /* 글 목록 불러오기 (posts.json 은 Jekyll 빌드가 _counseling/, _supervision/ 폴더의 글로 만든다) */
  function str(v) { return typeof v === "string" ? v : ""; }
  /* 항목 하나를 검사해 화면에서 쓸 형태로 바꾼다. 쓸 수 없는 글은 null (목록에서 빠짐) */
  function normalizePost(raw) {
    if (!raw || typeof raw !== "object") return null;
    if (typeof raw.id !== "string" || !raw.id) return null;
    if (typeof raw.title !== "string" || !raw.title.trim()) return null;
    if (!hasOwn(CATS, raw.category)) return null;
    var date = str(raw.date);
    var applyUrl = str(raw.applyUrl);
    return {
      id: raw.id,
      category: raw.category,
      title: raw.title.trim(),
      date: /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "",
      status: hasOwn(STATUS, raw.status) ? raw.status : "",
      summary: str(raw.summary),
      apply: raw.apply === true,
      applyUrl: /^https:\/\//.test(applyUrl) ? applyUrl : "",
      example: raw.example === true,
      html: str(raw.html)
    };
  }
  function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
  /* 날짜 최신순, 같은 날짜는 아이디 역순, 그다음 분류 순. 아이디가 겹치면 앞의 글 하나만 쓴다 */
  function preparePosts(data) {
    var raw = data && Array.isArray(data.posts) ? data.posts : [];
    var list = raw.map(normalizePost).filter(Boolean);
    list.sort(function (a, b) { return cmp(b.date, a.date) || cmp(b.id, a.id) || cmp(a.category, b.category); });
    var seen = Object.create(null);
    return list.filter(function (p) {
      if (seen[p.id]) return false;
      seen[p.id] = true;
      return true;
    });
  }

  route(false);
  fetch(POSTS_URL, { cache: "no-cache" })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(function (data) { posts = preparePosts(data); })
    .catch(function () { posts = []; loadFailed = true; })
    .then(function () {
      if (currentView === "home") {
        renderRecent("counseling");
        renderRecent("supervision");
        /* 최근 글이 그려져 높이가 바뀌었으면 저장된 위치를 다시 적용 */
        var y = savedScroll();
        if (y != null) jumpTo(y);
      }
      else route(false);
    });
})();
