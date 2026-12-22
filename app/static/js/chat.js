(function () {
  "use strict";
  const { t, esc, toast } = window.GW;
  const $ = (id) => document.getElementById(id);

  let history = [];
  let controller = null;

  const EMPTY_STATE = `<div class="chat-empty" id="hint">
    <div class="chat-empty-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg></div>
    <h3>${esc(t("Ask anything"))}</h3>
    <p>${esc(t("Pick a model, enter your API key and start chatting. Turn on Web search to get answers with live sources."))}</p>
    <div class="suggest">
      <button type="button" data-suggest="Explain how large language models work in simple terms.">${esc(t("Explain LLMs simply"))}</button>
      <button type="button" data-suggest="What are the latest AI model releases?">${esc(t("Latest AI releases"))}</button>
      <button type="button" data-suggest="Write a Python function that retries a failed HTTP request with backoff.">${esc(t("Write a Python helper"))}</button>
      <button type="button" data-suggest="Compare three popular open-source vector databases.">${esc(t("Compare vector DBs"))}</button>
    </div>
  </div>`;

  function currentModel() {
    return $("c-model").value;
  }

  function addBubble(role, text) {
    const hint = $("hint");
    if (hint) hint.remove();
    const el = document.createElement("div");
    el.className = "msg " + role;
    el.textContent = text;
    $("log").appendChild(el);
    $("log").scrollTop = $("log").scrollHeight;
    return el;
  }

  function setMeta(bubble, text) {
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = text;
    bubble.appendChild(meta);
  }

  function addSources(bubble, sources) {
    const box = document.createElement("div");
    box.className = "src-list";
    const label = document.createElement("span");
    label.className = "src-label";
    label.textContent = t("Sources");
    box.appendChild(label);
    sources.forEach((s, i) => {
      const a = document.createElement("a");
      a.className = "src";
      a.href = /^https?:\/\//i.test(String(s.url || "")) ? s.url : "#";
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "[" + (i + 1) + "] " + s.title;
      box.appendChild(a);
    });
    bubble.appendChild(box);
  }

  function setBusy(busy) {
    $("send").disabled = busy;
    $("stop").hidden = !busy;
  }

  async function errorMessage(resp) {
    const text = await resp.text();
    try {
      const data = JSON.parse(text);
      if (data.error && data.error.message) return data.error.message;
      if (typeof data.detail === "string") return data.detail;
    } catch (e) { /* fall through */ }
    return "HTTP " + resp.status + (text ? ": " + text.slice(0, 200) : "");
  }

  async function webSearch(query) {
    const resp = await fetch("/public/api/search?limit=6&q=" + encodeURIComponent(query));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || t("Search failed: HTTP {status}", { status: resp.status }));
    return data.results || [];
  }

  async function send(text) {
    const key = $("c-key").value.trim();
    const model = currentModel();
    if (!key) {
      toast(t("Enter your gateway API key first"), "err");
      $("c-key").focus();
      return;
    }
    if (!model) {
      toast(t("Choose a model first"), "err");
      return;
    }

    history.push({ role: "user", content: text });
    addBubble("user", text);

    const messages = [];
    const system = $("c-system").value.trim();
    if (system) messages.push({ role: "system", content: system });

    let sources = [];
    const searching = $("c-web").checked ? addBubble("assistant", t("Searching the web…")) : null;
    if (searching) {
      setBusy(true);
      try {
        sources = await webSearch(text);
      } catch (err) {
        sources = [];
        toast(err.message, "err");
      }
      searching.remove();
      if (sources.length) {
        const lines = sources
          .map((s, i) => "[" + (i + 1) + "] " + s.title + "\n" + s.url + "\n" + (s.snippet || ""))
          .join("\n\n");
        messages.push({
          role: "system",
          content:
            "Web search results for the user's message are below. Use them when relevant and cite sources with [n] markers matching the result numbers. If they do not answer the question, say so.\n\n" +
            lines,
        });
      }
    }
    messages.push(...history);

    const stream = $("c-stream").checked;
    const body = { model: model, messages: messages, stream: stream };
    if (stream) body.stream_options = { include_usage: true };

    const bubble = addBubble("assistant", "…");
    controller = new AbortController();
    setBusy(true);
    const started = performance.now();
    let answer = "";
    try {
      const resp = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer " + key,
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (!resp.ok) throw new Error(await errorMessage(resp));

      let usage = null;
      if (stream) {
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        bubble.textContent = "";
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
            try { obj = JSON.parse(payload); } catch (e) { continue; }
            if (obj.error) throw new Error(obj.error.message || t("Upstream error"));
            if (obj.usage) usage = obj.usage;
            const choice = obj.choices && obj.choices[0];
            const piece = choice && choice.delta && choice.delta.content;
            if (piece) {
              answer += piece;
              bubble.textContent = answer;
              $("log").scrollTop = $("log").scrollHeight;
            }
          }
        }
        if (!answer) bubble.textContent = t("(empty response)");
      } else {
        const data = await resp.json();
        const choice = data.choices && data.choices[0];
        answer = (choice && choice.message && choice.message.content) || "";
        bubble.textContent = answer || t("(empty response)");
        usage = data.usage || null;
      }

      if (sources.length) addSources(bubble, sources);
      const secs = ((performance.now() - started) / 1000).toFixed(1);
      setMeta(
        bubble,
        usage
          ? t("{secs}s · {input} in / {output} out", { secs: secs, input: usage.prompt_tokens ?? "?", output: usage.completion_tokens ?? "?" })
          : secs + "s"
      );
      if (answer) history.push({ role: "assistant", content: answer });
      else history.pop();
    } catch (err) {
      if (err.name === "AbortError") {
        bubble.textContent = answer || t("(stopped)");
        if (sources.length) addSources(bubble, sources);
        if (answer) history.push({ role: "assistant", content: answer });
        else history.pop();
      } else {
        bubble.className = "msg error";
        bubble.textContent = err.message;
        history.pop();
      }
    } finally {
      controller = null;
      setBusy(false);
      $("log").scrollTop = $("log").scrollHeight;
    }
  }

  $("form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("c-input").value.trim();
    if (!text || controller) return;
    $("c-input").value = "";
    $("c-input").style.height = "";
    send(text);
  });

  $("c-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("form").requestSubmit();
    }
  });
  $("c-input").addEventListener("input", () => {
    const el = $("c-input");
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 160) + "px";
  });

  $("stop").addEventListener("click", () => { if (controller) controller.abort(); });
  $("clear").addEventListener("click", () => {
    if (controller) controller.abort();
    history = [];
    $("log").innerHTML = EMPTY_STATE;
  });

  $("log").addEventListener("click", (event) => {
    const btn = event.target.closest("[data-suggest]");
    if (!btn) return;
    $("c-input").value = btn.getAttribute("data-suggest");
    $("c-input").dispatchEvent(new Event("input"));
    $("c-input").focus();
  });

  // Prefill from ?model=...&q=...&web=1
  const params = new URLSearchParams(window.location.search);
  const wantedModel = params.get("model");
  if (wantedModel) {
    const sel = $("c-model");
    if (!Array.from(sel.options).some((o) => o.value === wantedModel)) {
      const opt = document.createElement("option");
      opt.value = wantedModel;
      opt.textContent = wantedModel;
      sel.appendChild(opt);
    }
    sel.value = wantedModel;
  }
  if (params.get("web") === "1" || params.get("web") === "true") $("c-web").checked = true;
  const q = params.get("q");
  if (q) $("c-input").value = q;
})();
