(function () {
  "use strict";
  const { t, tn, esc, toast, fmtUsd, fmtCompact, renderMarkdown, copyText } = window.GW;

  const ICON_ASSISTANT =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15z"/></svg>';

  function init(opts) {
    const $ = (id) => document.getElementById(id);
    const app = $("playground-app");
    if (!app || app.dataset.pgReady === "1") return;
    if (!$("form") || !$("log") || !$("p-model")) return;
    app.dataset.pgReady = "1";

    const cfg = Object.assign(
      {
        mode: "admin",
        chatUrl: "/admin/api/playground/chat",
        catalogUrl: "/admin/api/playground/catalog",
        modelsUrl: "/admin/api/models",
        unauthorizedUrl: "/login",
        emptyText: t("No models available"),
        onDone: null,
      },
      opts || {}
    );

    const modelSelect = $("p-model");
    const modelCustom = $("p-model-custom");
    const servingSelect = $("p-serving");
    const log = $("log");
    const input = $("p-input");
    const form = $("form");
    const sendBtn = $("send");
    const stopBtn = $("stop");
    const routeHint = $("pg-route-hint");
    const modelMenu = $("pg-model-menu");
    const modelBtn = $("pg-model-btn");
    const modelPick = $("pg-model-pick");
    const modelSearch = $("pg-model-search");
    const modelList = $("pg-model-list");
    const modelEmpty = $("pg-model-empty");
    const settingsBtn = $("pg-settings-toggle");
    const settingsPanel = $("pg-settings");
    const EMPTY_HTML = log.innerHTML;

    let catalog = [];
    let byModel = new Map();
    let history = [];
    let controller = null;
    let syncedModel = "";
    let sessionId = 0;
    let lastRoute = null;

    function authRedirect() {
      window.location.href = cfg.unauthorizedUrl || "/login";
    }

    function readJson(resp) {
      return resp.text().then((text) => {
        if (!text) return null;
        try {
          return JSON.parse(text);
        } catch (e) {
          return { detail: text.slice(0, 200) };
        }
      });
    }

    async function requestJson(url, options) {
      let resp;
      try {
        resp = await fetch(
          url,
          Object.assign({ credentials: "same-origin", headers: { Accept: "application/json" } }, options || {})
        );
      } catch (err) {
        throw new Error(t("Network error: {message}", { message: err.message }));
      }
      if (resp.status === 401) {
        authRedirect();
        throw new Error(t("Session expired"));
      }
      const data = await readJson(resp);
      if (!resp.ok) {
        let detail =
          data && data.detail !== undefined
            ? data.detail
            : (data && data.error && data.error.message) || "HTTP " + resp.status;
        if (Array.isArray(detail)) {
          detail = detail
            .map((d) => (d.loc ? d.loc.filter((p) => p !== "body").join(".") + ": " : "") + d.msg)
            .join("; ");
        } else if (typeof detail !== "string") {
          detail = JSON.stringify(detail);
        }
        throw new Error(detail);
      }
      return data;
    }

    function normalizeEntry(item) {
      if (typeof item === "string") {
        return {
          model: item,
          free: false,
          input_per_mtok: 0,
          output_per_mtok: 0,
          context_length: 0,
          max_output_tokens: 0,
          pool: false,
          direct_endpoint: false,
          serving: [],
        };
      }
      const entry = Object.assign({}, item || {});
      entry.model = String(entry.model || "");
      entry.free = !!entry.free;
      entry.pool = !!entry.pool;
      entry.direct_endpoint = !!entry.direct_endpoint;
      entry.serving = Array.isArray(entry.serving) ? entry.serving : [];
      return entry;
    }

    function providerLabel(serving) {
      if (serving.provider_label) return serving.provider_label;
      const slug = String(serving.provider || "custom").trim() || "custom";
      return slug.replace(/[-_]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    }

    function servingLabel(serving, modelName) {
      if (serving.custom) return t("Custom endpoint");
      const provider = String(serving.provider || "").trim();
      const name = serving.name || "";
      let label =
        provider && provider !== "custom"
          ? providerLabel(serving) + " · " + name
          : name || providerLabel(serving);
      if (serving.upstream_model && serving.upstream_model !== modelName) {
        label += " → " + serving.upstream_model;
      }
      return label;
    }

    function currentModel() {
      return (modelCustom && modelCustom.value.trim()) || modelSelect.value;
    }

    function selectedServing() {
      if (!servingSelect || !servingSelect.value) return null;
      const opt = servingSelect.selectedOptions && servingSelect.selectedOptions[0];
      if (!opt) return null;
      return {
        value: servingSelect.value,
        upstream: opt.dataset.upstream || "",
        label: opt.dataset.label || opt.textContent || servingSelect.value,
      };
    }

    function priceText(entry) {
      if (entry.pool) return "";
      if (entry.free) return "";
      if (entry.input_per_mtok || entry.output_per_mtok) {
        return t("{input} / {output} per 1M tokens", {
          input: fmtUsd(entry.input_per_mtok),
          output: fmtUsd(entry.output_per_mtok),
        });
      }
      return t("Unpriced");
    }

    function modelSummary(entry) {
      const parts = [];
      if (entry.free) parts.push(t("Free model"));
      else if (entry.pool) parts.push(t("Model pool"));
      else parts.push(priceText(entry));
      if (entry.context_length) parts.push(t("{n} context", { n: fmtCompact(entry.context_length) }));
      if (entry.serving.length) parts.push(tn("{n} API", "{n} APIs", entry.serving.length));
      return parts.filter(Boolean).join(" · ");
    }

    function populateServing(modelName) {
      const entry = byModel.get(modelName);
      const serving = entry && entry.serving ? entry.serving : [];
      const prev = selectedServing();
      const opts = [`<option value="">${esc(t("Auto — smart failover"))}</option>`];
      serving.forEach((item) => {
        const label = servingLabel(item, modelName);
        opts.push(
          `<option value="${esc("channel:" + item.id)}" data-upstream="${esc(item.upstream_model || "")}" data-label="${esc(label)}">${esc(label)}</option>`
        );
      });
      servingSelect.innerHTML = opts.join("");
      servingSelect.disabled = serving.length === 0;
      if (prev && prev.value) {
        const match = Array.from(servingSelect.options).find(
          (opt) => opt.value === prev.value && (!prev.upstream || opt.dataset.upstream === prev.upstream)
        );
        if (match) {
          Array.from(servingSelect.options).forEach((opt) => {
            opt.selected = false;
          });
          match.selected = true;
        }
      }
      updateRouteHint();
    }

    function updateRouteHint() {
      if (!routeHint) return;
      const model = currentModel();
      if (!model) {
        routeHint.textContent = "";
        return;
      }
      const entry = byModel.get(model);
      if (!entry) {
        routeHint.textContent = t("Custom model — gateway routing applies");
        return;
      }
      const picked = selectedServing();
      if (picked) {
        routeHint.textContent = t("Pinned to {api}", { api: picked.label });
        return;
      }
      const count = entry.serving.length;
      if (count === 0) routeHint.textContent = t("Auto routing");
      else if (count === 1) {
        routeHint.textContent = t("Auto: routes through {api}", {
          api: servingLabel(entry.serving[0], model),
        });
      } else {
        routeHint.textContent = t("Auto: tries {n} APIs in priority order", { n: count });
      }
    }

    function syncModelUi() {
      const model = currentModel();
      syncedModel = model;
      const entry = byModel.get(model);
      const nameEl = $("pg-model-name");
      const subEl = $("pg-model-sub");
      const badgesEl = $("pg-model-badges");
      if (nameEl) nameEl.textContent = model || t("Choose a model");
      if (badgesEl) badgesEl.innerHTML = "";
      if (entry) {
        if (subEl) subEl.textContent = modelSummary(entry) || t("Model");
        if (badgesEl) {
          if (entry.free) badgesEl.insertAdjacentHTML("beforeend", `<span class="badge ok">${esc(t("Free"))}</span>`);
          if (entry.pool) badgesEl.insertAdjacentHTML("beforeend", `<span class="badge accent">${esc(t("Model pool"))}</span>`);
        }
      } else if (model) {
        if (subEl) subEl.textContent = t("Custom model");
      } else if (subEl) {
        subEl.textContent = t("Model");
      }
      updateRouteHint();
    }

    function renderModelMenu(query) {
      if (!modelList) return;
      const q = String(query || "").trim().toLowerCase();
      const current = currentModel();
      const items = catalog.filter((entry) => {
        if (!q) return true;
        if (entry.model.toLowerCase().includes(q)) return true;
        return entry.serving.some(
          (s) =>
            String(s.name || "").toLowerCase().includes(q) ||
            String(s.provider_label || "").toLowerCase().includes(q)
        );
      });
      modelList.innerHTML = items
        .map((entry) => {
          const badges = [];
          if (entry.free) badges.push(`<span class="badge ok">${esc(t("Free"))}</span>`);
          if (entry.pool) badges.push(`<span class="badge accent">${esc(t("Model pool"))}</span>`);
          const summary = modelSummary(entry) || t("Model");
          return (
            `<button type="button" class="mpick-opt" role="option" data-model="${esc(entry.model)}" aria-selected="${entry.model === current ? "true" : "false"}">` +
            `<span class="mpick-opt-main"><span class="mpick-opt-name">${esc(entry.model)}</span><span class="mpick-opt-sub">${esc(summary)}</span></span>` +
            `<span class="mpick-opt-badges">${badges.join("")}</span>` +
            `</button>`
          );
        })
        .join("");
      if (modelEmpty) modelEmpty.hidden = items.length > 0;
    }

    function positionModelMenu() {
      if (!modelMenu || !modelBtn || modelMenu.hidden) return;
      const rect = modelBtn.getBoundingClientRect();
      const margin = 12;
      const vw = window.innerWidth || document.documentElement.clientWidth || 0;
      const vh = window.innerHeight || document.documentElement.clientHeight || 0;
      if (!vw || !vh) return;
      const width = Math.min(440, Math.max(240, vw - margin * 2));
      const left = Math.min(Math.max(margin, rect.left), Math.max(margin, vw - margin - width));
      modelMenu.style.position = "fixed";
      modelMenu.style.width = Math.round(width) + "px";
      modelMenu.style.left = Math.round(left) + "px";
      modelMenu.style.right = "auto";
      modelMenu.style.top = "0px";
      const height = modelMenu.offsetHeight || 0;
      let top = rect.bottom + 8;
      if (height && top + height > vh - margin) {
        const above = rect.top - 8 - height;
        top = above >= margin ? above : Math.max(margin, vh - margin - height);
      }
      modelMenu.style.top = Math.round(Math.max(margin, top)) + "px";
    }

    function openModelMenu(open) {
      if (!modelMenu || !modelBtn) return;
      modelMenu.hidden = !open;
      modelBtn.setAttribute("aria-expanded", open ? "true" : "false");
      if (modelPick) modelPick.classList.toggle("open", open);
      if (open) {
        if (modelSearch) {
          modelSearch.value = "";
          renderModelMenu("");
        } else {
          renderModelMenu("");
        }
        positionModelMenu();
        if (modelSearch) window.setTimeout(() => modelSearch.focus(), 0);
      } else {
        modelMenu.style.top = "";
        modelMenu.style.left = "";
        modelMenu.style.width = "";
      }
    }

    function handleModelChange() {
      const model = currentModel();
      if (model && byModel.has(model)) {
        try {
          localStorage.setItem("gw_pg_model", model);
        } catch (e) {
          /* ignore */
        }
      }
      syncedModel = model;
      populateServing(model);
      syncModelUi();
      renderModelMenu(modelSearch ? modelSearch.value : "");
    }

    function buildModelSelect() {
      modelSelect.innerHTML = catalog.length
        ? catalog.map((entry) => `<option value="${esc(entry.model)}">${esc(entry.model)}</option>`).join("")
        : `<option value="">${esc(cfg.emptyText || t("No models available"))}</option>`;
    }

    function applyInitialModel() {
      const wanted = new URLSearchParams(window.location.search).get("model");
      let initial = "";
      if (wanted) {
        if (byModel.has(wanted)) initial = wanted;
        else if (modelCustom) modelCustom.value = wanted;
      }
      if (!initial && !(modelCustom && modelCustom.value.trim())) {
        let stored = "";
        try {
          stored = localStorage.getItem("gw_pg_model") || "";
        } catch (e) {
          /* ignore */
        }
        if (stored && byModel.has(stored)) initial = stored;
      }
      if (!initial && !(modelCustom && modelCustom.value.trim()) && catalog.length) {
        initial = catalog[0].model;
      }
      if (initial) modelSelect.value = initial;
    }

    async function loadCatalog() {
      let list = [];
      try {
        const data = await requestJson(cfg.catalogUrl);
        list = data && Array.isArray(data.models) ? data.models : [];
      } catch (err) {
        try {
          const fallback = await requestJson(cfg.modelsUrl);
          list = (fallback && fallback.models) || [];
        } catch (err2) {
          toast(err2.message || err.message, "err");
        }
      }
      catalog = list.map(normalizeEntry).filter((entry) => entry.model);
      byModel = new Map(catalog.map((entry) => [entry.model, entry]));
      buildModelSelect();
      applyInitialModel();
      handleModelChange();
    }

    function setBusy(busy) {
      sendBtn.disabled = busy;
      stopBtn.hidden = !busy;
    }

    function scrollLog() {
      log.scrollTop = log.scrollHeight;
    }

    function addBubble(role, text) {
      const hint = $("hint");
      if (hint) hint.remove();
      const row = document.createElement("div");
      row.className = "msg-row " + role;
      const stack = document.createElement("div");
      stack.className = "msg-stack";
      if (role === "assistant") {
        const avatar = document.createElement("div");
        avatar.className = "msg-avatar";
        avatar.setAttribute("aria-hidden", "true");
        avatar.innerHTML = ICON_ASSISTANT;
        row.appendChild(avatar);
      }
      const el = document.createElement("div");
      el.className = "msg " + role;
      if (role === "assistant") {
        el.innerHTML = `<span class="typing-dots" aria-label="${esc(t("Thinking…"))}"><i></i><i></i><i></i></span>`;
      } else {
        el.textContent = text;
      }
      stack.appendChild(el);
      row.appendChild(stack);
      log.appendChild(row);
      scrollLog();
      return el;
    }

    function setMeta(bubble, text) {
      const meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = text;
      bubble.appendChild(meta);
    }

    function renderAssistantContent(bubble, reasoning, answer, streaming) {
      let html = "";
      if (reasoning) {
        html += `<details class="msg-reasoning"><summary>${esc(t("Reasoning"))}</summary><div class="md">${renderMarkdown(reasoning)}</div></details>`;
      }
      if (answer) {
        html += `<div class="md">${renderMarkdown(answer)}</div>`;
      } else if (!reasoning && !streaming) {
        html += `<div class="md"><p>${esc(t("(empty response)"))}</p></div>`;
      }
      if (!html) {
        html = `<span class="typing-dots" aria-label="${esc(t("Thinking…"))}"><i></i><i></i><i></i></span>`;
      }
      bubble.innerHTML = html;
    }

    function addCopyButton(bubble, raw) {
      const stack = bubble.closest(".msg-stack") || bubble.parentNode;
      if (!stack || !raw) return;
      const tools = document.createElement("div");
      tools.className = "msg-tools";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "msg-copy";
      btn.title = t("Copy reply");
      btn.setAttribute("aria-label", t("Copy reply"));
      btn.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
      btn.addEventListener("click", () => copyText(raw));
      tools.appendChild(btn);
      stack.appendChild(tools);
    }

    function decodeHeader(value) {
      try {
        return decodeURIComponent(value || "");
      } catch (e) {
        return value || "";
      }
    }

    function readServingHeaders(resp, picked) {
      const id = resp.headers.get("x-gateway-serving-id") || "";
      const rawName = resp.headers.get("x-gateway-serving-name") || "";
      const provider = resp.headers.get("x-gateway-serving-provider") || "";
      const providerLabelText = resp.headers.get("x-gateway-serving-provider-label") || "";
      const upstream = resp.headers.get("x-gateway-serving-model") || "";
      if (!id && !rawName && !provider) {
        if (!picked) return null;
        return {
          id: picked.value.replace(/^channel:/, ""),
          name: picked.label,
          provider: "",
          providerLabel: "",
          upstream: picked.upstream,
        };
      }
      return {
        id,
        name: decodeHeader(rawName),
        provider: decodeHeader(provider),
        providerLabel: decodeHeader(providerLabelText),
        upstream: decodeHeader(upstream),
      };
    }

    function routeText(route, picked) {
      if (route) {
        const provider = route.providerLabel || route.provider || "";
        const custom = !route.provider || route.provider === "custom";
        if (route.name && provider && !custom) return provider + " · " + route.name;
        if (route.name) return route.name;
        if (provider) return provider;
      }
      if (picked) return picked.label;
      return t("Auto routing");
    }

    function metaText(model, route, picked, secs, usage) {
      const parts = [model, routeText(route, picked)];
      if (usage) {
        parts.push(
          t("{secs}s · {input} in / {output} out", {
            secs: secs,
            input: usage.prompt_tokens ?? "?",
            output: usage.completion_tokens ?? "?",
          })
        );
      } else {
        parts.push(secs + "s");
      }
      return parts.join(" · ");
    }

    async function errorMessage(resp) {
      const text = await resp.text();
      try {
        const data = JSON.parse(text);
        if (data && data.error && data.error.message) return data.error.message;
        if (data && typeof data.detail === "string") return data.detail;
      } catch (e) {
        /* fall through */
      }
      return `HTTP ${resp.status}${text ? ": " + text.slice(0, 200) : ""}`;
    }

    async function consumeStream(resp, bubble) {
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let answer = "";
      let reasoning = "";
      let usage = null;
      let queued = false;
      let lastRender = 0;

      const paint = (force) => {
        if (force) {
          queued = false;
          lastRender = performance.now();
          renderAssistantContent(bubble, reasoning, answer, true);
          scrollLog();
          return;
        }
        if (queued) return;
        queued = true;
        const run = () => {
          queued = false;
          lastRender = performance.now();
          renderAssistantContent(bubble, reasoning, answer, true);
          scrollLog();
        };
        if (performance.now() - lastRender > 45) run();
        else window.requestAnimationFrame(run);
      };

      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (!payload || payload === "[DONE]") continue;
          let obj;
          try {
            obj = JSON.parse(payload);
          } catch (e) {
            continue;
          }
          if (obj.error) throw new Error(obj.error.message || t("Upstream error"));
          if (obj.usage) usage = obj.usage;
          const choice = obj.choices && obj.choices[0];
          const delta = choice && (choice.delta || choice.message);
          if (!delta) continue;
          const thought = delta.reasoning_content || delta.reasoning;
          if (typeof thought === "string" && thought) {
            reasoning += thought;
            paint(false);
          }
          const piece = delta.content;
          if (typeof piece === "string" && piece) {
            answer += piece;
            paint(false);
          }
        }
      }
      paint(true);
      return { answer: answer, reasoning: reasoning, usage: usage };
    }

    async function send(text) {
      const model = currentModel();
      if (!model) {
        toast(t("Choose a model first"), "err");
        return;
      }
      if (model !== syncedModel) handleModelChange();

      const mySession = sessionId;
      history.push({ role: "user", content: text });
      addBubble("user", text);

      const messages = [];
      const system = $("p-system").value.trim();
      if (system) messages.push({ role: "system", content: system });
      messages.push(...history);

      const stream = $("p-stream").checked;
      const body = { model: model, messages: messages, stream: stream };
      if (stream) body.stream_options = { include_usage: true };
      const temp = parseFloat($("p-temp").value);
      if (Number.isFinite(temp)) body.temperature = temp;
      const max = parseInt($("p-max").value, 10);
      if (Number.isFinite(max) && max > 0) body.max_tokens = max;

      const picked = selectedServing();
      const headers = { "Content-Type": "application/json" };
      if (picked) {
        headers["X-Gateway-Serving"] = picked.value;
        if (picked.upstream) headers["X-Gateway-Serving-Model"] = picked.upstream;
      }

      const bubble = addBubble("assistant", "");
      controller = new AbortController();
      lastRoute = null;
      setBusy(true);
      const started = performance.now();
      let answer = "";
      let reasoning = "";

      try {
        const resp = await fetch(cfg.chatUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: headers,
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (resp.status === 401) {
          authRedirect();
          return;
        }
        if (!resp.ok) throw new Error(await errorMessage(resp));
        const route = readServingHeaders(resp, picked);
        lastRoute = route;

        if (stream) {
          const out = await consumeStream(resp, bubble);
          answer = out.answer;
          reasoning = out.reasoning;
          if (mySession !== sessionId) return;
          renderAssistantContent(bubble, reasoning, answer, false);
          const secs = ((performance.now() - started) / 1000).toFixed(1);
          setMeta(bubble, metaText(model, route, picked, secs, out.usage));
          if (answer || reasoning) {
            const raw = answer || reasoning;
            history.push({ role: "assistant", content: raw });
            addCopyButton(bubble, raw);
          } else {
            history.pop();
          }
        } else {
          const data = await resp.json().catch(() => null);
          if (!data) throw new Error(t("Upstream error"));
          if (data.error) throw new Error(data.error.message || t("Upstream error"));
          const choice = data.choices && data.choices[0];
          const msg = (choice && choice.message) || {};
          answer = typeof msg.content === "string" ? msg.content : "";
          reasoning = msg.reasoning_content || msg.reasoning || "";
          if (mySession !== sessionId) return;
          renderAssistantContent(bubble, reasoning, answer, false);
          const secs = ((performance.now() - started) / 1000).toFixed(1);
          setMeta(bubble, metaText(model, route, picked, secs, data.usage));
          if (answer || reasoning) {
            const raw = answer || reasoning;
            history.push({ role: "assistant", content: raw });
            addCopyButton(bubble, raw);
          } else {
            history.pop();
          }
        }
        if (cfg.onDone) {
          try {
            cfg.onDone();
          } catch (e) {
            /* ignore */
          }
        }
      } catch (err) {
        if (mySession !== sessionId) return;
        if (err.name === "AbortError") {
          if (answer || reasoning) {
            renderAssistantContent(bubble, reasoning, answer, false);
            const raw = answer || reasoning;
            history.push({ role: "assistant", content: raw });
            addCopyButton(bubble, raw);
            const secs = ((performance.now() - started) / 1000).toFixed(1);
            setMeta(bubble, metaText(model, lastRoute, picked, secs, null));
          } else {
            bubble.textContent = t("(stopped)");
            history.pop();
          }
        } else {
          bubble.className = "msg error";
          bubble.textContent = err.message;
          history.pop();
          if (cfg.mode === "portal" && /balance|credit/i.test(err.message)) {
            toast(t("Add credit in Billing to keep chatting"), "err");
          }
        }
      } finally {
        if (mySession === sessionId) {
          controller = null;
          setBusy(false);
          scrollLog();
        }
      }
    }

    function autoGrow() {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 180) + "px";
    }

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text || controller) return;
      input.value = "";
      input.style.height = "";
      send(text);
    });

    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    input.addEventListener("input", autoGrow);

    stopBtn.addEventListener("click", () => {
      if (controller) controller.abort();
    });

    $("clear").addEventListener("click", () => {
      sessionId += 1;
      const active = controller;
      controller = null;
      if (active) active.abort();
      setBusy(false);
      history = [];
      log.innerHTML = EMPTY_HTML;
      input.value = "";
      input.style.height = "";
      input.focus();
    });

    log.addEventListener("click", (event) => {
      const suggest = event.target.closest("[data-suggest]");
      if (suggest) {
        input.value = suggest.getAttribute("data-suggest") || "";
        autoGrow();
        input.focus();
        return;
      }
      const copyBtn = event.target.closest(".md-copy");
      if (copyBtn) {
        const code = copyBtn.closest(".md-code") && copyBtn.closest(".md-code").querySelector("pre code");
        if (code) copyText(code.textContent || "");
      }
    });

    if (modelSelect) {
      modelSelect.addEventListener("change", () => {
        if (modelCustom) modelCustom.value = "";
        handleModelChange();
      });
    }
    if (modelCustom) {
      modelCustom.addEventListener("input", handleModelChange);
    }
    if (servingSelect) {
      servingSelect.addEventListener("change", updateRouteHint);
    }

    if (modelBtn) {
      modelBtn.addEventListener("click", () => openModelMenu(modelMenu.hidden));
    }
    if (modelSearch) {
      modelSearch.addEventListener("input", () => {
        renderModelMenu(modelSearch.value);
        positionModelMenu();
      });
      modelSearch.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown") {
          const first = modelList && modelList.querySelector(".mpick-opt");
          if (first) {
            event.preventDefault();
            first.focus();
          }
        } else if (event.key === "Escape") {
          event.preventDefault();
          openModelMenu(false);
          modelBtn.focus();
        }
      });
    }
    if (modelList) {
      modelList.addEventListener("click", (event) => {
        const opt = event.target.closest(".mpick-opt");
        if (!opt) return;
        const model = opt.getAttribute("data-model") || "";
        if (modelCustom) modelCustom.value = "";
        modelSelect.value = model;
        openModelMenu(false);
        handleModelChange();
        input.focus();
      });
      modelList.addEventListener("keydown", (event) => {
        const opts = Array.from(modelList.querySelectorAll(".mpick-opt"));
        const idx = opts.indexOf(document.activeElement);
        if (event.key === "ArrowDown") {
          event.preventDefault();
          if (opts[(idx + 1) % opts.length]) opts[(idx + 1) % opts.length].focus();
        } else if (event.key === "ArrowUp") {
          event.preventDefault();
          if (idx > 0) opts[idx - 1].focus();
          else if (modelSearch) modelSearch.focus();
        } else if (event.key === "Escape") {
          event.preventDefault();
          openModelMenu(false);
          modelBtn.focus();
        }
      });
    }
    document.addEventListener("click", (event) => {
      if (!modelPick || !modelMenu || modelMenu.hidden) return;
      if (!event.target.closest || !event.target.closest("#pg-model-pick")) openModelMenu(false);
    });
    window.addEventListener("resize", () => openModelMenu(false));
    window.addEventListener(
      "scroll",
      (event) => {
        if (!modelMenu || modelMenu.hidden) return;
        if (event.target && modelMenu.contains(event.target)) return;
        openModelMenu(false);
      },
      true
    );

    if (settingsBtn && settingsPanel) {
      settingsBtn.addEventListener("click", () => {
        const open = settingsPanel.hidden;
        settingsPanel.hidden = !open;
        settingsBtn.setAttribute("aria-expanded", open ? "true" : "false");
        settingsBtn.classList.toggle("active", open);
        if (open) {
          const first = settingsPanel.querySelector("textarea, input, select");
          if (first) first.focus();
        }
      });
    }

    loadCatalog();
  }

  window.GWPlayground = { init: init };
})();
