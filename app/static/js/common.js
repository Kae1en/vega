(function () {
  "use strict";

  const STRINGS = (window.GW_I18N && window.GW_I18N.strings) || {};
  const LOCALE = window.GW_LANG || undefined;

  // Translate English source text using the current interface language.
  function t(text, vars) {
    if (typeof text !== "string") return text;
    let out = Object.prototype.hasOwnProperty.call(STRINGS, text) ? STRINGS[text] : text;
    if (vars) {
      Object.keys(vars).forEach((key) => {
        out = out.split("{" + key + "}").join(String(vars[key]));
      });
    }
    return out;
  }
  function tn(one, many, n, vars) {
    return t(n === 1 ? one : many, Object.assign({ n: n }, vars || {}));
  }
  window.t = t;
  window.tn = tn;

  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

  async function api(path, options) {
    const opts = Object.assign({ method: "GET" }, options || {});
    const init = { method: opts.method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch("/admin/api" + path, init);
    } catch (err) {
      throw new Error(t("Network error: {message}", { message: err.message }));
    }
    if (resp.status === 401) {
      window.location.href = "/login";
      throw new Error(t("Session expired"));
    }
    let data = null;
    const text = await resp.text();
    if (text) {
      try { data = JSON.parse(text); } catch (e) { data = { detail: text.slice(0, 200) }; }
    }
    if (!resp.ok) {
      let detail = data && data.detail !== undefined ? data.detail : "HTTP " + resp.status;
      if (Array.isArray(detail)) {
        detail = detail.map((d) => (d.loc ? d.loc.filter((p) => p !== "body").join(".") + ": " : "") + d.msg).join("; ");
      } else if (typeof detail !== "string") {
        detail = JSON.stringify(detail);
      }
      throw new Error(detail);
    }
    return data;
  }

  function toast(message, kind) {
    const box = document.getElementById("toasts");
    const el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = typeof message === "string" ? t(message) : message;
    box.appendChild(el);
    setTimeout(() => el.remove(), kind === "err" ? 6000 : 3200);
  }

  const nf = new Intl.NumberFormat(LOCALE || "en-US");
  const fmtInt = (n) => nf.format(Math.round(Number(n) || 0));
  function fmtCompact(n) {
    n = Number(n) || 0;
    if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(2) + "B";
    if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1) + "K";
    return fmtInt(n);
  }
  function fmtUsd(n) {
    n = Number(n) || 0;
    if (n === 0) return "$0.00";
    if (Math.abs(n) < 0.01) return "$" + n.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
    return "$" + n.toFixed(n < 100 ? 4 : 2).replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1");
  }
  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString(LOCALE);
  }
  function fmtAgo(iso) {
    if (!iso) return t("never");
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 60) return t("just now");
    if (s < 3600) return t("{n}m ago", { n: Math.floor(s / 60) });
    if (s < 86400) return t("{n}h ago", { n: Math.floor(s / 3600) });
    return t("{n}d ago", { n: Math.floor(s / 86400) });
  }

  function renderMarkdown(source) {
    const text = String(source == null ? "" : source).replace(/\r\n?/g, "\n");
    if (!text) return "";
    const blocks = [];
    const stash = (html) => {
      const key = "\u0000B" + blocks.length + "\u0000";
      blocks.push(html);
      return key;
    };
    const work = text.replace(/```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g, (match, lang, code) => {
      const language = String(lang || "").trim().split(/\s+/)[0] || "";
      const codeText = String(code || "").replace(/\n$/, "");
      const label = language ? `<span>${esc(language)}</span>` : "<span>code</span>";
      return stash(
        `<div class="md-code"><div class="md-code-head">${label}<button type="button" class="md-copy">${esc(t("Copy code"))}</button></div><pre><code>${esc(codeText)}</code></pre></div>`
      );
    });
    const inline = (raw) => {
      let s = esc(raw);
      const codes = [];
      s = s.replace(/`([^`]+)`/g, (m, c) => {
        const key = "\u0000C" + codes.length + "\u0000";
        codes.push(`<code>${c}</code>`);
        return key;
      });
      s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      s = s.replace(/__([^_]+)__/g, "<strong>$1</strong>");
      s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
      s = s.replace(/~~([^~]+)~~/g, "<del>$1</del>");
      s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
      s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
      codes.forEach((code, i) => {
        s = s.split("\u0000C" + i + "\u0000").join(code);
      });
      return s;
    };
    const out = [];
    let para = [];
    let list = null;
    let quote = [];
    const flushPara = () => {
      if (para.length) {
        out.push(`<p>${para.map(inline).join("<br>")}</p>`);
        para = [];
      }
    };
    const flushList = () => {
      if (list) {
        out.push(`<${list.type}>${list.items.map((item) => `<li>${inline(item)}</li>`).join("")}</${list.type}>`);
        list = null;
      }
    };
    const flushQuote = () => {
      if (quote.length) {
        out.push(`<blockquote>${quote.map(inline).join("<br>")}</blockquote>`);
        quote = [];
      }
    };
    const flushAll = () => {
      flushPara();
      flushList();
      flushQuote();
    };
    for (const line of work.split("\n")) {
      if (/^\s*$/.test(line)) {
        flushAll();
        continue;
      }
      const placeholder = line.match(/^\u0000B(\d+)\u0000$/);
      if (placeholder) {
        flushAll();
        out.push(blocks[Number(placeholder[1])]);
        continue;
      }
      const heading = line.match(/^\s{0,3}(#{1,4})\s+(.*)$/);
      if (heading) {
        flushAll();
        const level = Math.min(4, heading[1].length) + 2;
        out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
        continue;
      }
      const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
      if (bullet) {
        flushPara();
        flushQuote();
        if (!list || list.type !== "ul") {
          flushList();
          list = { type: "ul", items: [] };
        }
        list.items.push(bullet[1]);
        continue;
      }
      const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (numbered) {
        flushPara();
        flushQuote();
        if (!list || list.type !== "ol") {
          flushList();
          list = { type: "ol", items: [] };
        }
        list.items.push(numbered[1]);
        continue;
      }
      const quoted = line.match(/^\s*>\s?(.*)$/);
      if (quoted) {
        flushPara();
        flushList();
        quote.push(quoted[1]);
        continue;
      }
      if (list) {
        list.items[list.items.length - 1] += " " + line.trim();
        continue;
      }
      if (quote.length) {
        quote.push(line);
        continue;
      }
      para.push(line);
    }
    flushAll();
    let html = out.join("\n");
    blocks.forEach((block, i) => {
      html = html.split("\u0000B" + i + "\u0000").join(block);
    });
    return html;
  }

  function openModal(id) {
    const dlg = document.getElementById(id);
    if (dlg && !dlg.open) dlg.showModal();
  }
  function closeModal(id) {
    const dlg = document.getElementById(id);
    if (dlg && dlg.open) dlg.close();
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (e) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); } catch (err) { toast("Copy failed", "err"); return; }
      ta.remove();
    }
    toast("Copied", "ok");
  }

  function debounce(fn, ms) {
    let timer;
    return function () {
      const args = arguments;
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(null, args), ms);
    };
  }

  // ---- themes + christmas mode ----
  const SNOW_SVG = [
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M12 2v20M4.2 6.5l15.6 11M19.8 6.5L4.2 17.5"/><path d="M12 5.5l-2.4 1.7M12 5.5l2.4 1.7M12 18.5l-2.4-1.7M12 18.5l2.4-1.7M6.8 8l1.8 1.6M6.8 8l.1-2.6M17.2 8l-1.8 1.6M17.2 8l-.1-2.6"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"><path d="M12 3v18M4.5 7.5l15 9M19.5 7.5l-15 9"/><path d="M9.5 4L12 6.3 14.5 4M9.5 20L12 17.7 14.5 20"/></svg>',
  ];

  const THEMES = ["light", "dark", "christmas"];
  function resolveTheme() {
    const raw = (document.documentElement.getAttribute("data-theme") || "").toLowerCase();
    if (THEMES.indexOf(raw) !== -1) return raw;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  function applyTheme(name, persist) {
    document.documentElement.setAttribute("data-theme", name);
    if (persist !== false) {
      try { localStorage.setItem("gw_theme", name); } catch (e) {}
    }
    startSnow();
    syncThemeButtons();
  }
  function syncThemeButtons() {
    const mode = resolveTheme();
    const cap = mode.charAt(0).toUpperCase() + mode.slice(1);
    document.querySelectorAll("[data-theme-cycle]").forEach((el) => {
      el.setAttribute("data-mode", mode);
      const label = el.dataset["label" + cap];
      if (label) {
        el.setAttribute("aria-label", label);
        el.setAttribute("title", label);
      }
    });
  }

  // Falling snow: light on CPU/GPU (plain transforms, no filters) so phones stay smooth.
  function startSnow() {
    const root = document.documentElement;
    const isXmas = root.getAttribute("data-theme") === "christmas";
    const existing = document.getElementById("snow");
    if (!isXmas) {
      if (existing) existing.remove();
      return;
    }
    if (existing) return;
    const box = document.createElement("div");
    box.id = "snow";
    box.setAttribute("aria-hidden", "true");
    for (let i = 0; i < 28; i += 1) {
      const near = i % 3 === 0;
      const size = near ? 16 + Math.random() * 12 : 7 + Math.random() * 6;
      const flake = document.createElement("span");
      flake.className = "flake";
      flake.style.left = (Math.random() * 100).toFixed(2) + "%";
      flake.style.width = size.toFixed(0) + "px";
      flake.style.height = size.toFixed(0) + "px";
      flake.style.setProperty("--op", (near ? 0.75 + Math.random() * 0.2 : 0.45 + Math.random() * 0.25).toFixed(2));
      flake.style.setProperty("--dur", (near ? 8 + Math.random() * 6 : 14 + Math.random() * 10).toFixed(1) + "s");
      flake.style.setProperty("--delay", (-Math.random() * 18).toFixed(1) + "s");
      flake.style.setProperty("--sway", (10 + Math.random() * 30).toFixed(0) + "px");
      if (near) {
        flake.innerHTML = SNOW_SVG[i % 2];
        flake.style.color = ["#8fbde4", "#7fb2df", "#ffffff"][i % 3];
      } else {
        flake.classList.add("dot");
      }
      box.appendChild(flake);
    }
    document.body.appendChild(box);
  }

  function cycleTheme() {
    const next = THEMES[(THEMES.indexOf(resolveTheme()) + 1) % THEMES.length];
    applyTheme(next);
    document.querySelectorAll("[data-theme-cycle]").forEach((btn) => {
      btn.classList.remove("theme-pulse");
      void btn.offsetWidth;
      btn.classList.add("theme-pulse");
      window.setTimeout(() => btn.classList.remove("theme-pulse"), 420);
    });
  }
  // Delegated: works even if a button is re-rendered or a direct listener is missed.
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (target.closest("[data-theme-cycle]")) {
      event.preventDefault();
      cycleTheme();
    }
  });

  startSnow();
  syncThemeButtons();

  function splitList(text) {
    return String(text || "")
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  // "a=b" lines -> {a: b}
  function parsePairs(text, sep) {
    const out = {};
    String(text || "").split("\n").forEach((line) => {
      line = line.trim();
      if (!line) return;
      const i = line.indexOf(sep);
      if (i < 1) return;
      const k = line.slice(0, i).trim();
      const v = line.slice(i + sep.length).trim();
      if (k && v) out[k] = v;
    });
    return out;
  }
  const pairsToText = (obj, sep) => Object.entries(obj || {}).map(([k, v]) => k + sep + v).join("\n");

  document.addEventListener("click", (event) => {
    const closer = event.target.closest("[data-close]");
    if (closer) closeModal(closer.getAttribute("data-close"));
    const copier = event.target.closest("[data-copy]");
    if (copier) copyText(copier.getAttribute("data-copy"));
  });
  document.addEventListener("click", (event) => {
    if (event.target instanceof HTMLDialogElement && event.target.classList.contains("modal")) event.target.close();
  });


  // ---- off-canvas navigation (admin + portal) ----
  const appSidebar = document.getElementById("app-sidebar");
  const appScrim = document.querySelector(".app-scrim[data-nav-close]");
  const appMenuBtn = document.querySelector(".app-menu-btn");
  const appCloseBtns = Array.from(document.querySelectorAll(".sidebar-close"));
  let appNavOpen = false;
  function setAppNav(open, restoreFocus) {
    if (!appSidebar || !appMenuBtn) return;
    appNavOpen = !!open;
    document.body.classList.toggle("nav-open", appNavOpen);
    appMenuBtn.setAttribute("aria-expanded", appNavOpen ? "true" : "false");
    const label = appNavOpen ? appMenuBtn.dataset.labelClose : appMenuBtn.dataset.labelOpen;
    if (label) appMenuBtn.setAttribute("aria-label", label);
    if (appScrim) appScrim.hidden = !appNavOpen;
    if (appNavOpen) {
      const closeBtn = appCloseBtns[0];
      if (closeBtn) setTimeout(() => closeBtn.focus({ preventScroll: true }), 30);
    } else if (restoreFocus) {
      appMenuBtn.focus({ preventScroll: true });
    }
  }
  if (appSidebar && appMenuBtn) {
    appMenuBtn.addEventListener("click", () => setAppNav(!appNavOpen, true));
    appCloseBtns.forEach((btn) => btn.addEventListener("click", () => setAppNav(false, true)));
    if (appScrim) appScrim.addEventListener("click", () => setAppNav(false, true));
    appSidebar.querySelectorAll(".nav a").forEach((link) => {
      link.addEventListener("click", () => { if (appNavOpen) setAppNav(false, false); });
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && appNavOpen) setAppNav(false, true);
    });
    window.addEventListener("resize", () => {
      if (appNavOpen && window.innerWidth > 860) setAppNav(false, false);
    });
  }

  // ---- language switcher: flag + short country name dropdown ----
  const LANG_CARET = '<svg class="lang-caret" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M4 6l4 4 4-4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function closeLangMenus(except) {
    document.querySelectorAll(".lang-pick.is-open").forEach((wrap) => {
      if (wrap === except) return;
      wrap.classList.remove("is-open");
      const btn = wrap.querySelector(".lang-btn");
      const menu = wrap.querySelector(".lang-menu");
      if (btn) btn.setAttribute("aria-expanded", "false");
      if (menu) menu.hidden = true;
    });
  }

  function syncLangPick(wrap) {
    const sel = wrap.querySelector("select");
    if (!sel) return;
    const code = sel.value;
    const opt = sel.options[sel.selectedIndex] || null;
    const shortText = opt ? (opt.textContent || "").trim() : "";
    if (code) wrap.setAttribute("data-lang", code);
    const flag = wrap.querySelector(".lang-btn .lang-flag");
    if (flag && code) flag.setAttribute("data-flag", code);
    const fullName = (opt && opt.getAttribute("data-name")) || shortText;
    const label = wrap.querySelector(".lang-btn-label");
    if (label) {
      label.textContent = shortText;
      label.title = fullName;
    }
    const btn = wrap.querySelector(".lang-btn");
    if (btn) {
      btn.title = fullName;
      if (btn.dataset.baseLabel) btn.setAttribute("aria-label", btn.dataset.baseLabel + ": " + fullName);
    }
    wrap.querySelectorAll(".lang-opt").forEach((item) => {
      const on = item.getAttribute("data-value") === code;
      item.setAttribute("aria-selected", on ? "true" : "false");
      item.setAttribute("tabindex", on ? "0" : "-1");
    });
  }

  function chooseLang(wrap, code) {
    const sel = wrap.querySelector("select");
    if (!sel) return;
    const changed = sel.value !== code;
    sel.value = code;
    if (wrap._langClose) wrap._langClose(false);
    if (changed) sel.dispatchEvent(new Event("change", { bubbles: true }));
    else syncLangPick(wrap);
  }

  function enhanceLangPick(wrap) {
    if (wrap.dataset.langEnhanced) return;
    const sel = wrap.querySelector("select");
    if (!sel) return;
    wrap.dataset.langEnhanced = "1";
    wrap.classList.add("is-enhanced");

    let flag = wrap.querySelector(":scope > .lang-flag");
    if (!flag) {
      flag = document.createElement("span");
      flag.className = "lang-flag";
    }
    flag.setAttribute("aria-hidden", "true");
    if (sel.value) flag.setAttribute("data-flag", sel.value);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "lang-btn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    const aria = sel.getAttribute("aria-label");
    btn.dataset.baseLabel = aria || "Language";
    if (aria) btn.setAttribute("aria-label", aria);
    btn.appendChild(flag);
    const label = document.createElement("span");
    label.className = "lang-btn-label";
    btn.appendChild(label);
    btn.insertAdjacentHTML("beforeend", LANG_CARET);

    const menu = document.createElement("div");
    menu.className = "lang-menu";
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    Array.from(sel.options).forEach((opt) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "lang-opt";
      item.setAttribute("role", "option");
      item.setAttribute("data-value", opt.value);
      item.setAttribute("tabindex", "-1");
      const oflag = document.createElement("span");
      oflag.className = "lang-flag";
      oflag.setAttribute("data-flag", opt.value);
      oflag.setAttribute("aria-hidden", "true");
      item.appendChild(oflag);
      const otext = document.createElement("span");
      otext.className = "lang-opt-label";
      otext.textContent = (opt.textContent || "").trim();
      item.appendChild(otext);
      item.addEventListener("click", () => chooseLang(wrap, opt.value));
      menu.appendChild(item);
    });

    const openMenu = (focusSelected) => {
      closeLangMenus(wrap);
      wrap.classList.add("is-open");
      btn.setAttribute("aria-expanded", "true");
      menu.hidden = false;
      if (focusSelected) {
        const cur = menu.querySelector('.lang-opt[aria-selected="true"]') || menu.querySelector(".lang-opt");
        if (cur) cur.focus();
      }
    };
    const closeMenu = (restoreFocus) => {
      wrap.classList.remove("is-open");
      btn.setAttribute("aria-expanded", "false");
      menu.hidden = true;
      if (restoreFocus) btn.focus();
    };
    wrap._langClose = closeMenu;

    btn.addEventListener("click", () => {
      if (wrap.classList.contains("is-open")) closeMenu(false);
      else openMenu(false);
    });
    btn.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openMenu(true);
      }
    });
    menu.addEventListener("keydown", (event) => {
      const items = Array.from(menu.querySelectorAll(".lang-opt"));
      const idx = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        items[(idx + 1) % items.length].focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        items[(idx - 1 + items.length) % items.length].focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        if (items[0]) items[0].focus();
      } else if (event.key === "End") {
        event.preventDefault();
        if (items[items.length - 1]) items[items.length - 1].focus();
      } else if (event.key === "Escape") {
        event.preventDefault();
        closeMenu(true);
      } else if (event.key === "Tab") {
        closeMenu(false);
      }
    });

    sel.setAttribute("tabindex", "-1");
    sel.setAttribute("aria-hidden", "true");
    wrap.appendChild(btn);
    wrap.appendChild(menu);

    sel.addEventListener("change", () => syncLangPick(wrap));
    syncLangPick(wrap);
  }

  function syncLangPicks(root) {
    const scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll(".lang-pick").forEach((wrap) => {
      enhanceLangPick(wrap);
      syncLangPick(wrap);
    });
  }
  document.addEventListener("click", (event) => {
    if (!event.target || !event.target.closest || !event.target.closest(".lang-pick")) closeLangMenus(null);
  });
  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!target || target.tagName !== "SELECT" || !target.classList.contains("lang-select")) return;
    const form = target.form;
    if (form) form.submit();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeLangMenus(null);
  });
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => syncLangPicks());
  } else {
    syncLangPicks();
  }

  // ---- scroll reveal for below-the-fold blocks (progressive enhancement) ----
  function initReveal() {
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce || !("IntersectionObserver" in window)) return;
    const selectors = [
      ".pub-section > .pub-stats",
      ".pub-section > .pub-features",
      ".pub-section > .mk-grid",
      ".pub-section > .pub-snippet-group",
      ".docs-body > .docs-section",
      ".content > .grid > *",
      ".content > .stack > *",
    ].join(", ");
    let els;
    try { els = Array.from(document.querySelectorAll(selectors)); } catch (e) { return; }
    els = els.filter((el) => {
      const rect = el.getBoundingClientRect();
      return rect.height > 0 && rect.top > window.innerHeight * 0.92;
    });
    if (!els.length) return;
    els.forEach((el, i) => {
      el.classList.add("reveal");
      el.style.setProperty("--reveal-delay", Math.min(i % 6, 5) * 45 + "ms");
    });
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        io.unobserve(entry.target);
      });
    }, { rootMargin: "0px 0px -6% 0px", threshold: 0.04 });
    els.forEach((el) => io.observe(el));
    window.setTimeout(() => {
      els.forEach((el) => el.classList.add("is-visible"));
    }, 9000);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initReveal);
  } else {
    initReveal();
  }

  window.GW = { api, t, tn, esc, toast, fmtInt, fmtCompact, fmtUsd, fmtDate, fmtAgo, renderMarkdown, openModal, closeModal, copyText, debounce, splitList, parsePairs, pairsToText, syncLangPicks };
})();
