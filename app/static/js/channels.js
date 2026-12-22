(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, fmtAgo, openModal, closeModal, splitList, parsePairs, pairsToText } = window.GW;
  const $ = (id) => document.getElementById(id);

  let channels = [];
  let editingId = null;
  let editingHasKey = false;
  let testingId = null;

  function protocolLabel(proto) {
    if (proto === "anthropic") return t("Anthropic Messages");
    if (proto === "gemini") return t("Google Gemini");
    return t("OpenAI-compatible");
  }

  function updateKeyHelp() {
    const proto = $("f-protocol").value;
    if (editingHasKey) {
      $("f-key-help").textContent = t("A key is already stored. Type a new one only if you want to replace it.");
    } else if (proto === "anthropic") {
      $("f-key-help").textContent = t("Stored on this server and sent to the upstream in the x-api-key header.");
    } else if (proto === "gemini") {
      $("f-key-help").textContent = t("Stored on this server and sent to the upstream in the x-goog-api-key header.");
    } else {
      $("f-key-help").textContent = t("Stored on this server and sent to the upstream as a Bearer token.");
    }
  }

  function modelChips(list) {
    if (!list.length) return `<span class="sub">${esc(t("none"))}</span>`;
    const shown = list.slice(0, 3).map((m) => `<span class="chip">${esc(m)}</span>`).join("");
    const more = list.length > 3 ? `<span class="chip" title="${esc(list.slice(3).join(", "))}">+${list.length - 3}</span>` : "";
    return `<div class="chips">${shown}${more}</div>`;
  }

  function statusBadge(c) {
    if (!c.enabled) return `<span class="badge err"><span class="dot"></span>${esc(t("Disabled"))}</span>`;
    if (c.consecutive_failures > 0) return `<span class="badge warn"><span class="dot"></span>${esc(t("{n} fails in a row", { n: c.consecutive_failures }))}</span>`;
    return `<span class="badge ok"><span class="dot"></span>${esc(t("Enabled"))}</span>`;
  }

  function render() {
    $("rows").innerHTML = channels.length
      ? channels.map((c) => {
          const test = c.last_test_at
            ? `<span class="badge ${c.last_test_ok ? "ok" : "err"}" title="${esc(c.last_error || "")}">${esc(c.last_test_ok ? t("OK") : t("Failed"))}${c.last_test_ms != null ? " · " + c.last_test_ms + " ms" : ""}</span><div class="sub">${esc(fmtAgo(c.last_test_at))}</div>`
            : `<span class="sub">${esc(t("never"))}</span>`;
          return `<tr data-id="${c.id}">
            <td><strong>${esc(c.name)}</strong><div class="sub mono trunc" title="${esc(c.base_url)}">${esc(c.base_url)}</div>
              <div class="sub">${esc(protocolLabel(c.protocol))} · ${c.has_key ? esc(t("key {key}", { key: c.api_key_masked })) : esc(t("no key"))}</div></td>
            <td>${statusBadge(c)}</td>
            <td>${modelChips(c.models)}</td>
            <td class="num nowrap">${c.priority} / ${c.weight}</td>
            <td class="num nowrap">${fmtInt(c.total_requests)}<div class="sub">${esc(t("{n} failed", { n: fmtInt(c.total_failures) }))}</div></td>
            <td>${test}</td>
            <td><div class="actions">
              <button class="btn sm" data-act="test">${esc(t("Test"))}</button>
              <button class="btn sm" data-act="toggle">${esc(c.enabled ? t("Disable") : t("Enable"))}</button>
              <button class="btn sm" data-act="edit">${esc(t("Edit"))}</button>
              <button class="btn sm danger" data-act="delete">${esc(t("Delete"))}</button>
            </div></td></tr>`;
        }).join("")
      : `<tr><td colspan="7" class="empty">${esc(t("No channels yet. Click"))} <strong>${esc(t("Add channel"))}</strong> ${esc(t("and pick a template."))}</td></tr>`;
  }

  async function load() {
    try {
      channels = await api("/channels");
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function fillForm(c) {
    editingId = c ? c.id : null;
    editingHasKey = !!(c && c.has_key);
    $("modal-title").textContent = c ? t("Edit channel") : t("Add channel");
    $("f-provider").value = c && [...$("f-provider").options].some((o) => o.value === c.provider) ? c.provider : "custom";
    $("f-protocol").value = c && ["openai", "anthropic", "gemini"].includes(c.protocol) ? c.protocol : "openai";
    $("f-name").value = c ? c.name : "";
    $("f-url").value = c ? c.base_url : "";
    $("f-key").value = "";
    $("f-key").placeholder = c && c.has_key ? c.api_key_masked + "  " + t("(leave blank to keep)") : "sk-…";
    updateKeyHelp();
    $("f-models").value = c ? c.models.join("\n") : "";
    $("f-mapping").value = c ? pairsToText(c.model_mapping, "=") : "";
    $("f-headers").value = c ? pairsToText(c.extra_headers, ": ") : "";
    $("f-pri").value = c ? c.priority : 0;
    $("f-wt").value = c ? c.weight : 1;
    $("f-to").value = c ? c.timeout : 120;
    $("f-enabled").checked = c ? c.enabled : true;
  }

  $("add").addEventListener("click", () => {
    fillForm(null);
    openModal("channel-modal");
  });

  $("f-provider").addEventListener("change", () => {
    const opt = $("f-provider").selectedOptions[0];
    if (!opt || editingId !== null) return;
    if (opt.value !== "custom") {
      $("f-url").value = opt.dataset.url;
      if (!$("f-name").value.trim()) $("f-name").value = opt.dataset.name;
    }
    $("f-protocol").value = opt.dataset.protocol || "openai";
    updateKeyHelp();
  });

  $("f-protocol").addEventListener("change", updateKeyHelp);

  $("fetch-models").addEventListener("click", async (event) => {
    const btn = event.currentTarget;
    btn.disabled = true;
    btn.textContent = t("Fetching…");
    try {
      const body = { base_url: $("f-url").value.trim(), api_key: $("f-key").value.trim(), channel_id: editingId, protocol: $("f-protocol").value };
      const headers = parsePairs($("f-headers").value, ":");
      if (Object.keys(headers).length) body.extra_headers = headers;
      const res = await api("/channels/fetch-models", { method: "POST", body });
      const merged = [...new Set([...splitList($("f-models").value), ...res.models])];
      $("f-models").value = merged.join("\n");
      toast(tn("Fetched {n} model", "Fetched {n} models", res.models.length, { n: res.models.length }), "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = t("Fetch from upstream");
    }
  });

  $("channel-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = {
      name: $("f-name").value.trim(),
      provider: $("f-provider").value,
      protocol: $("f-protocol").value,
      base_url: $("f-url").value.trim(),
      api_key: $("f-key").value.trim(),
      models: splitList($("f-models").value),
      model_mapping: parsePairs($("f-mapping").value, "="),
      extra_headers: parsePairs($("f-headers").value, ":"),
      priority: parseInt($("f-pri").value, 10) || 0,
      weight: parseInt($("f-wt").value, 10) || 1,
      timeout: parseFloat($("f-to").value) || 120,
      enabled: $("f-enabled").checked,
    };
    const btn = $("save");
    btn.disabled = true;
    try {
      if (editingId === null) await api("/channels", { method: "POST", body });
      else await api("/channels/" + editingId, { method: "PUT", body });
      closeModal("channel-modal");
      toast(t("Channel saved"), "ok");
      await load();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  function openTest(c) {
    testingId = c.id;
    $("t-name").textContent = c.name;
    $("t-mode").value = "models";
    $("t-model-wrap").hidden = true;
    $("t-model").value = "";
    $("t-result").innerHTML = "";
    openModal("test-modal");
  }

  $("t-mode").addEventListener("change", () => {
    $("t-model-wrap").hidden = $("t-mode").value !== "chat";
  });

  $("t-run").addEventListener("click", async (event) => {
    const btn = event.currentTarget;
    btn.disabled = true;
    $("t-result").innerHTML = `<span class="sub">${esc(t("Testing…"))}</span>`;
    try {
      const res = await api(`/channels/${testingId}/test`, {
        method: "POST",
        body: { mode: $("t-mode").value, model: $("t-model").value.trim() },
      });
      $("t-result").innerHTML = `<div class="alert ${res.ok ? "" : "err"}" style="${res.ok ? "background:var(--ok-soft);color:var(--ok)" : ""}">${esc(res.ok ? t("Reachable") : t("Failed"))} · ${res.ms} ms</div><pre class="code" style="white-space:pre-wrap">${esc(res.detail)}</pre>`;
      await load();
    } catch (err) {
      $("t-result").innerHTML = `<div class="alert err">${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  });

  $("rows").addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const id = parseInt(btn.closest("tr").dataset.id, 10);
    const channel = channels.find((c) => c.id === id);
    if (!channel) return;
    const act = btn.dataset.act;
    try {
      if (act === "edit") {
        fillForm(channel);
        openModal("channel-modal");
      } else if (act === "test") {
        openTest(channel);
      } else if (act === "toggle") {
        await api(`/channels/${id}/toggle`, { method: "POST" });
        await load();
      } else if (act === "delete") {
        if (!confirm(t('Delete channel "{name}"? Request logs are kept.', { name: channel.name }))) return;
        await api("/channels/" + id, { method: "DELETE" });
        toast(t("Channel deleted"), "ok");
        await load();
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  load();
})();
