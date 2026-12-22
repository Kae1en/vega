(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, fmtCompact, fmtUsd, fmtAgo, fmtDate, openModal, closeModal, splitList, copyText } = window.GW;
  const $ = (id) => document.getElementById(id);

  let tokens = [];
  let editingId = null;
  let freshKey = "";

  $("usage-snippet").textContent =
    `curl ${location.origin}/v1/chat/completions \\\n` +
    `  -H "Authorization: Bearer sk-gw-…" \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"Hello"}]}'\n\n` +
    `# OpenAI SDKs: base_url = ${location.origin}/v1`;

  function statusBadge(tok) {
    if (!tok.enabled) return `<span class="badge err"><span class="dot"></span>${esc(t("Disabled"))}</span>`;
    if (tok.expired) return `<span class="badge err"><span class="dot"></span>${esc(t("Expired"))}</span>`;
    if (tok.quota_usd > 0 && tok.used_usd >= tok.quota_usd) return `<span class="badge warn"><span class="dot"></span>${esc(t("Quota used"))}</span>`;
    return `<span class="badge ok"><span class="dot"></span>${esc(t("Active"))}</span>`;
  }

  function quotaCell(tok) {
    const counts = `<div class="sub">${esc(tn("{n} request · {tokens} tokens", "{n} requests · {tokens} tokens", tok.request_count, { n: fmtInt(tok.request_count), tokens: fmtCompact(tok.used_tokens) }))}</div>`;
    if (tok.quota_usd <= 0) return `${esc(fmtUsd(tok.used_usd))} <span class="sub">${esc(t("of unlimited"))}</span>${counts}`;
    const pct = Math.min(100, (tok.used_usd / tok.quota_usd) * 100);
    return `${esc(fmtUsd(tok.used_usd))} <span class="sub">${esc(t("of {quota}", { quota: fmtUsd(tok.quota_usd) }))}</span>
      <div class="bar ${pct >= 90 ? "hot" : ""}" style="margin:5px 0 3px"><span style="width:${pct.toFixed(1)}%"></span></div>${counts}`;
  }

  function limitsCell(tok) {
    const parts = [];
    parts.push(tok.allowed_models.length ? tn("{n} model", "{n} models", tok.allowed_models.length, { n: tok.allowed_models.length }) : t("all models"));
    if (tok.rpm_limit > 0) parts.push(`${tok.rpm_limit} rpm`);
    if (tok.expires_at) parts.push(t("exp {date}", { date: new Date(tok.expires_at).toLocaleDateString(window.GW_LANG || undefined) }));
    return `<span class="sub" title="${esc(tok.allowed_models.join(", "))}">${esc(parts.join(" · "))}</span>`;
  }

  function render() {
    $("rows").innerHTML = tokens.length
      ? tokens.map((tok) => `<tr data-id="${tok.id}">
          <td><strong>${esc(tok.name)}</strong><div class="sub mono nowrap">${esc(tok.key_display)}</div><div class="sub nowrap">${esc(t("created {when}", { when: fmtDate(tok.created_at) }))}</div></td>
          <td>${statusBadge(tok)}</td>
          <td>${quotaCell(tok)}</td>
          <td>${limitsCell(tok)}</td>
          <td class="sub nowrap">${esc(fmtAgo(tok.last_used_at))}</td>
          <td><div class="actions">
            <button class="btn sm" data-act="edit">${esc(t("Edit"))}</button>
            <button class="btn sm" data-act="reset" title="${esc(t("Zero the usage counters"))}">${esc(t("Reset"))}</button>
            <button class="btn sm danger" data-act="delete">${esc(t("Delete"))}</button>
          </div></td></tr>`).join("")
      : `<tr><td colspan="6" class="empty">${esc(t("No keys yet. Create one to start sending traffic through the gateway."))}</td></tr>`;
  }

  async function load() {
    try {
      tokens = await api("/tokens");
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function fillForm(tok) {
    editingId = tok ? tok.id : null;
    $("modal-title").textContent = tok ? t("Edit key") : t("Create key");
    $("f-name").value = tok ? tok.name : "";
    $("f-quota").value = tok ? tok.quota_usd : 0;
    $("f-rpm").value = tok ? tok.rpm_limit : 0;
    $("f-exp").value = tok && tok.expires_at ? tok.expires_at.slice(0, 10) : "";
    $("f-models").value = tok ? tok.allowed_models.join("\n") : "";
    $("f-enabled").checked = tok ? tok.enabled : true;
  }

  $("add").addEventListener("click", () => {
    fillForm(null);
    openModal("token-modal");
  });

  $("token-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = {
      name: $("f-name").value.trim(),
      enabled: $("f-enabled").checked,
      quota_usd: parseFloat($("f-quota").value) || 0,
      rpm_limit: parseInt($("f-rpm").value, 10) || 0,
      allowed_models: splitList($("f-models").value),
      expires_at: $("f-exp").value || null,
    };
    const btn = $("save");
    btn.disabled = true;
    try {
      if (editingId === null) {
        const res = await api("/tokens", { method: "POST", body });
        closeModal("token-modal");
        freshKey = res.key;
        $("new-key").textContent = freshKey;
        openModal("key-modal");
      } else {
        await api("/tokens/" + editingId, { method: "PUT", body });
        closeModal("token-modal");
        toast(t("Key updated"), "ok");
      }
      await load();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("copy-key").addEventListener("click", () => copyText(freshKey));
  $("key-modal").addEventListener("close", () => {
    freshKey = "";
    $("new-key").textContent = "";
  });

  $("rows").addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const id = parseInt(btn.closest("tr").dataset.id, 10);
    const token = tokens.find((tok) => tok.id === id);
    if (!token) return;
    try {
      if (btn.dataset.act === "edit") {
        fillForm(token);
        openModal("token-modal");
      } else if (btn.dataset.act === "reset") {
        if (!confirm(t('Reset usage counters for "{name}"?', { name: token.name }))) return;
        await api(`/tokens/${id}/reset-usage`, { method: "POST" });
        toast(t("Usage reset"), "ok");
        await load();
      } else if (btn.dataset.act === "delete") {
        if (!confirm(t('Delete key "{name}"? Apps using it will stop working immediately.', { name: token.name }))) return;
        await api("/tokens/" + id, { method: "DELETE" });
        toast(t("Key deleted"), "ok");
        await load();
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  load();
})();
