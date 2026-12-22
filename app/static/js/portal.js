(function () {
  "use strict";

  const { t, tn, esc, toast, fmtInt, fmtCompact, fmtDate, fmtAgo, copyText, splitList, openModal, closeModal } =
    window.GW;
  const LOCALE = window.GW_LANG || undefined;
  const $ = (id) => document.getElementById(id);
  const page = document.body.dataset.page || "";

  // ------------------------------------------------------------ portal API

  async function papi(path, options) {
    const opts = options || {};
    const init = {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch("/account/api" + path, init);
    } catch (err) {
      throw new Error(t("Network error: {message}", { message: err.message }));
    }
    if (resp.status === 401) {
      window.location.href = "/signin?next=" + encodeURIComponent(window.location.pathname + window.location.search);
      throw new Error(t("Session expired"));
    }
    let data = null;
    const text = await resp.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = { detail: text.slice(0, 200) };
      }
    }
    if (!resp.ok) {
      let detail = data && data.detail !== undefined ? data.detail : "HTTP " + resp.status;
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

  // ------------------------------------------------------------ formatting

  function money(n) {
    n = Number(n) || 0;
    if (n === 0) return "$0.00";
    if (Math.abs(n) < 0.01) return "$" + n.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
    return "$" + n.toFixed(2);
  }

  function signedMoney(n) {
    n = Number(n) || 0;
    if (n === 0) return money(0);
    return (n > 0 ? "+" : "-") + money(Math.abs(n));
  }

  function pct(rate) {
    if (rate === null || rate === undefined) return "—";
    return (Number(rate) * 100).toFixed(1) + "%";
  }

  function price(v) {
    v = Number(v) || 0;
    if (!v) return "$0";
    if (v < 0.01) return "$" + v.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
    return "$" + v.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
  }

  function codeBadge(r) {
    return `<span class="badge ${r.success ? "ok" : "err"}"><span class="dot"></span>${esc(
      String(r.status_code || (r.success ? t("OK") : t("Error")))
    )}</span>`;
  }

  function statusName(code) {
    return code === "operational" ? t("Operational") : code === "degraded" ? t("Degraded") : t("Outage");
  }

  function statusBadge(code, label) {
    const cls = code === "operational" ? "ok" : code === "degraded" ? "warn" : "err";
    return `<span class="badge ${cls}"><span class="dot"></span>${esc(label || statusName(code))}</span>`;
  }

  async function refreshBalance() {
    const me = await papi("/me");
    const side = $("side-balance");
    if (side) side.textContent = money(me.balance_usd);
    const pg = $("p-balance");
    if (pg) pg.textContent = money(me.balance_usd);
    return me;
  }

  // ------------------------------------------------------------ chart

  function drawChart(el, data, daily) {
    if (!el) return;
    if (!data || !data.length) {
      el.innerHTML = `<div class="empty">${esc(t("No data in this window yet."))}</div>`;
      return;
    }
    const total = data.reduce((sum, b) => sum + b.ok + b.err, 0);
    if (!total) {
      el.innerHTML = `<div class="empty">${esc(t("No requests recorded in this window yet."))}</div>`;
      return;
    }
    const W = 760, H = 260, L = 38, R = 8, T = 10, B = 28;
    const innerW = W - L - R, innerH = H - T - B;
    const max = Math.max(1, ...data.map((b) => b.ok + b.err));
    const niceMax = (() => {
      const mag = Math.pow(10, Math.floor(Math.log10(max)));
      const n = max / mag;
      return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
    })();
    const slot = innerW / data.length;
    const bw = Math.max(2, slot * 0.7);
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t("Requests over time"))}">`;
    for (let i = 0; i <= 4; i += 1) {
      const y = T + innerH - (innerH * i) / 4;
      svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y}" y2="${y}"/>`;
      svg += `<text class="tick" x="${L - 6}" y="${y + 4}" text-anchor="end">${esc(fmtCompact((niceMax * i) / 4))}</text>`;
    }
    const every = Math.max(1, Math.ceil(data.length / 8));
    data.forEach((b, i) => {
      const x = L + slot * i + (slot - bw) / 2;
      const hOk = (b.ok / niceMax) * innerH;
      const hErr = (b.err / niceMax) * innerH;
      const when = new Date(b.t);
      const label = daily
        ? when.toLocaleDateString(LOCALE, { month: "short", day: "numeric" })
        : when.toLocaleTimeString(LOCALE, { hour: "numeric" });
      const tip = `${daily ? when.toLocaleDateString(LOCALE) : when.toLocaleString(LOCALE)} — ${t("{ok} ok, {errors} errors", { ok: b.ok, errors: b.err })}`;
      if (hOk > 0) svg += `<rect class="b-ok" x="${x}" y="${T + innerH - hOk - hErr}" width="${bw}" height="${hOk}" rx="2"><title>${esc(tip)}</title></rect>`;
      if (hErr > 0) svg += `<rect class="b-err" x="${x}" y="${T + innerH - hErr}" width="${bw}" height="${hErr}" rx="2"><title>${esc(tip)}</title></rect>`;
      if (hOk === 0 && hErr === 0) svg += `<rect x="${x}" y="${T}" width="${bw}" height="${innerH}" fill="transparent"><title>${esc(tip)}</title></rect>`;
      if (i % every === 0) svg += `<text class="tick" x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">${esc(label)}</text>`;
    });
    el.innerHTML = svg + "</svg>";
  }

  // ------------------------------------------------------------ overview

  async function initOverview() {
    const base = window.location.origin + "/v1";
    const baseEl = $("o-base");
    if (baseEl) baseEl.textContent = base;
    document.querySelectorAll("[data-copy-base]").forEach((btn) => {
      btn.dataset.copy = base;
    });
    try {
      const data = await papi("/overview");
      $("o-balance").textContent = money(data.user.balance_usd);
      const today = data.today;
      $("o-req").textContent = fmtInt(today.requests);
      $("o-req-h").textContent = t("{ok} ok · {errors} failed", { ok: fmtInt(today.ok), errors: fmtInt(today.errors) });
      $("o-spent").textContent = money(data.month.cost_usd);
      $("o-spent-h").textContent = tn("{n} request", "{n} requests", data.month.requests, { n: fmtInt(data.month.requests) });
      $("o-tokens").textContent = fmtCompact(data.month.total_tokens);
      $("o-tokens-h").textContent = t("{input} in · {output} out", { input: fmtCompact(data.month.prompt_tokens), output: fmtCompact(data.month.completion_tokens) });
      $("o-keys").textContent = tn("{active} active of {total} key", "{active} active of {total} keys", data.keys.total, { active: fmtInt(data.keys.active), total: fmtInt(data.keys.total) });
      $("o-okrate").textContent = pct(data.week.success_rate);
      drawChart($("o-chart"), data.buckets, data.daily);

      $("o-top").innerHTML = data.top_models.length
        ? data.top_models
            .map(
              (m) => `<tr>
                <td class="mono">${esc(m.model)}</td>
                <td class="num">${fmtInt(m.requests)}</td>
                <td class="num">${fmtCompact(m.tokens)}</td>
                <td class="num">${esc(money(m.cost_usd))}</td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="4" class="empty">${esc(t("No usage yet — try the playground."))}</td></tr>`;

      $("o-recent").innerHTML = data.recent.length
        ? data.recent
            .map(
              (r) => `<tr>
                <td class="sub nowrap" title="${esc(fmtDate(r.ts))}">${esc(fmtAgo(r.ts))}</td>
                <td class="mono">${esc(r.model || "—")}${r.stream ? ` <span class="badge">${esc(t("stream"))}</span>` : ""}</td>
                <td>${codeBadge(r)}</td>
                <td class="num">${fmtCompact(r.total_tokens)}</td>
                <td class="num">${esc(money(r.cost_usd))}</td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="5" class="empty">${esc(t("No requests yet."))} <a href="/dashboard/playground">${esc(t("Try the playground →"))}</a></td></tr>`;
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ------------------------------------------------------------ API keys

  async function initKeys() {
    let keys = [];
    let editingId = null;
    let freshKey = "";

    const base = window.location.origin + "/v1";
    const snippet = $("usage-snippet");
    if (snippet) {
      snippet.textContent =
        `curl ${base}/chat/completions \\\n` +
        `  -H "Authorization: Bearer sk-gw-…" \\\n` +
        `  -H "Content-Type: application/json" \\\n` +
        `  -d '{"model":"your-model","messages":[{"role":"user","content":"Hello"}]}'\n\n` +
        `# OpenAI SDKs: base_url = ${base}`;
    }

    function keyStatus(tok) {
      if (!tok.enabled) return `<span class="badge err"><span class="dot"></span>${esc(t("Disabled"))}</span>`;
      if (tok.expired) return `<span class="badge err"><span class="dot"></span>${esc(t("Expired"))}</span>`;
      if (tok.quota_usd > 0 && tok.used_usd >= tok.quota_usd) return `<span class="badge warn"><span class="dot"></span>${esc(t("Quota used"))}</span>`;
      return `<span class="badge ok"><span class="dot"></span>${esc(t("Active"))}</span>`;
    }

    function usageCell(tok) {
      const counts = `<div class="sub">${esc(tn("{n} request · {tokens} tokens", "{n} requests · {tokens} tokens", tok.request_count, { n: fmtInt(tok.request_count), tokens: fmtCompact(tok.used_tokens) }))}</div>`;
      if (tok.quota_usd <= 0) return `${esc(money(tok.used_usd))} <span class="sub">${esc(t("of unlimited"))}</span>${counts}`;
      const p = Math.min(100, (tok.used_usd / tok.quota_usd) * 100);
      return `${esc(money(tok.used_usd))} <span class="sub">${esc(t("of {quota}", { quota: money(tok.quota_usd) }))}</span>
        <div class="bar ${p >= 90 ? "hot" : ""}" style="margin:5px 0 3px"><span style="width:${p.toFixed(1)}%"></span></div>${counts}`;
    }

    function limitsCell(tok) {
      const parts = [];
      parts.push(tok.allowed_models.length ? tn("{n} model", "{n} models", tok.allowed_models.length, { n: tok.allowed_models.length }) : t("all models"));
      if (tok.rpm_limit > 0) parts.push(`${tok.rpm_limit} rpm`);
      if (tok.expires_at) parts.push(t("exp {date}", { date: new Date(tok.expires_at).toLocaleDateString(LOCALE) }));
      return `<span class="sub" title="${esc(tok.allowed_models.join(", "))}">${esc(parts.join(" · "))}</span>`;
    }

    function render() {
      $("rows").innerHTML = keys.length
        ? keys
            .map(
              (tok) => `<tr data-id="${tok.id}">
                <td><strong>${esc(tok.name)}</strong><div class="sub mono nowrap">${esc(tok.key_display)}</div><div class="sub nowrap">${esc(t("created {when}", { when: fmtDate(tok.created_at) }))}</div></td>
                <td>${keyStatus(tok)}</td>
                <td>${usageCell(tok)}</td>
                <td>${limitsCell(tok)}</td>
                <td class="sub nowrap">${esc(fmtAgo(tok.last_used_at))}</td>
                <td><div class="actions">
                  <button class="btn sm" data-act="edit">${esc(t("Edit"))}</button>
                  <button class="btn sm" data-act="toggle">${esc(tok.enabled ? t("Disable") : t("Enable"))}</button>
                  <button class="btn sm danger" data-act="delete">${esc(t("Delete"))}</button>
                </div></td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="6" class="empty">${esc(t("No keys yet. Create one to start calling the gateway from your apps."))}</td></tr>`;
    }

    async function load() {
      try {
        keys = await papi("/keys");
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

    const addBtn = $("add");
    if (addBtn) {
      addBtn.addEventListener("click", () => {
        fillForm(null);
        openModal("token-modal");
      });
    }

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
      if (!body.name) {
        toast(t("Give the key a name"), "err");
        return;
      }
      const btn = $("save");
      btn.disabled = true;
      try {
        if (editingId === null) {
          const res = await papi("/keys", { method: "POST", body });
          closeModal("token-modal");
          freshKey = res.key;
          $("new-key").textContent = res.key;
          openModal("key-modal");
        } else {
          await papi("/keys/" + editingId, { method: "PUT", body });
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

    const copyBtn = $("copy-key");
    if (copyBtn) copyBtn.addEventListener("click", () => copyText(freshKey));
    const keyModal = $("key-modal");
    if (keyModal) {
      keyModal.addEventListener("close", () => {
        freshKey = "";
        $("new-key").textContent = "";
      });
    }

    $("rows").addEventListener("click", async (event) => {
      const btn = event.target.closest("button[data-act]");
      if (!btn) return;
      const row = btn.closest("tr");
      const id = parseInt(row.dataset.id, 10);
      const token = keys.find((tok) => tok.id === id);
      if (!token) return;
      try {
        if (btn.dataset.act === "edit") {
          fillForm(token);
          openModal("token-modal");
        } else if (btn.dataset.act === "toggle") {
          await papi(`/keys/${id}/toggle`, { method: "POST" });
          toast(token.enabled ? t("Key disabled") : t("Key enabled"), "ok");
          await load();
        } else if (btn.dataset.act === "delete") {
          if (!confirm(t('Delete key "{name}"? Apps using it will stop working immediately.', { name: token.name }))) return;
          await papi("/keys/" + id, { method: "DELETE" });
          toast(t("Key deleted"), "ok");
          await load();
        }
      } catch (err) {
        toast(err.message, "err");
      }
    });

    load();
  }

  // ------------------------------------------------------------ playground

  function initPlayground() {
    if (!window.GWPlayground) return;
    window.GWPlayground.init({
      mode: "portal",
      chatUrl: "/account/api/playground/chat",
      catalogUrl: "/account/api/playground/catalog",
      modelsUrl: "/account/api/playground/models",
      unauthorizedUrl: "/signin?next=" + encodeURIComponent("/dashboard/playground"),
      emptyText: t("No models available"),
      onDone: () => {
        refreshBalance().catch(() => {});
      },
    });
  }

  // ------------------------------------------------------------ usage

  function initUsage() {
    let pageNo = 1;
    const pageSize = 25;

    async function load() {
      const params = new URLSearchParams({
        hours: $("u-hours").value,
        page: String(pageNo),
        page_size: String(pageSize),
      });
      if ($("u-status").value) params.set("status", $("u-status").value);
      if ($("u-model").value) params.set("model", $("u-model").value);
      try {
        const data = await papi("/usage?" + params.toString());

        const sel = $("u-model");
        const current = sel.value;
        const models = data.models || [];
        sel.innerHTML = [`<option value="">${esc(t("All models"))}</option>`]
          .concat(models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`))
          .join("");
        if (current && models.includes(current)) sel.value = current;

        const totals = data.totals;
        $("u-req").textContent = fmtInt(totals.requests);
        $("u-req-h").textContent = t("{ok} ok · {errors} failed", { ok: fmtInt(totals.ok), errors: fmtInt(totals.errors) });
        $("u-rate").textContent = pct(totals.success_rate);
        $("u-rate-h").textContent = totals.requests ? t("Avg latency {ms} ms", { ms: fmtInt(totals.avg_latency_ms) }) : t("No requests in this window");
        $("u-tok").textContent = fmtCompact(totals.total_tokens);
        $("u-tok-h").textContent = t("{input} in · {output} out", { input: fmtCompact(totals.prompt_tokens), output: fmtCompact(totals.completion_tokens) });
        $("u-cost").textContent = money(totals.cost_usd);

        drawChart($("u-chart"), data.buckets, data.daily);

        $("u-top-sub").textContent = data.top_models.length ? t("by requests") : "";
        $("u-top").innerHTML = data.top_models.length
          ? data.top_models
              .map(
                (m) => `<tr>
                  <td class="mono">${esc(m.model)}</td>
                  <td class="num">${fmtInt(m.requests)}</td>
                  <td class="num">${fmtCompact(m.tokens)}</td>
                  <td class="num">${esc(money(m.cost_usd))}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="4" class="empty">${esc(t("No usage in this window yet."))}</td></tr>`;

        const logs = data.logs;
        const total = logs.total;
        $("u-log-sub").textContent = tn("{n} matching request", "{n} matching requests", total, { n: fmtInt(total) });
        $("u-rows").innerHTML = logs.items.length
          ? logs.items
              .map(
                (r) => `<tr>
                  <td class="sub nowrap" title="${esc(fmtDate(r.ts))}">${esc(fmtAgo(r.ts))}</td>
                  <td><span class="mono">${esc(r.model || "—")}</span>${
                    r.error ? `<div class="sub trunc" title="${esc(r.error)}">${esc(r.error)}</div>` : ""
                  }</td>
                  <td class="sub nowrap">${esc(r.endpoint || "—")}${r.stream ? " · " + esc(t("stream")) : ""}</td>
                  <td class="sub">${esc(r.token_name || t("Playground"))}</td>
                  <td>${codeBadge(r)}</td>
                  <td class="num">${fmtInt(r.prompt_tokens)} / ${fmtInt(r.completion_tokens)}<div class="sub">${esc(t("{n} total", { n: fmtCompact(r.total_tokens) }))}</div></td>
                  <td class="num">${fmtInt(r.latency_ms)} ms</td>
                  <td class="num">${esc(money(r.cost_usd))}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="8" class="empty">${esc(t("No requests match these filters yet."))}</td></tr>`;

        const pages = Math.max(1, Math.ceil(total / pageSize));
        $("u-prev").disabled = pageNo <= 1;
        $("u-next").disabled = pageNo >= pages;
        $("u-pageinfo").textContent = total
          ? t("Page {page} of {pages} · showing {from}–{to} of {total}", {
              page: pageNo,
              pages: pages,
              from: (pageNo - 1) * pageSize + 1,
              to: Math.min(total, pageNo * pageSize),
              total: fmtInt(total),
            })
          : t("No requests to show");
      } catch (err) {
        toast(err.message, "err");
      }
    }

    ["u-hours", "u-status"].forEach((id) => {
      $(id).addEventListener("change", () => {
        pageNo = 1;
        load();
      });
    });
    $("u-model").addEventListener("change", () => {
      pageNo = 1;
      load();
    });
    $("u-refresh").addEventListener("click", load);
    $("u-prev").addEventListener("click", () => {
      if (pageNo > 1) {
        pageNo -= 1;
        load();
      }
    });
    $("u-next").addEventListener("click", () => {
      pageNo += 1;
      load();
    });

    load();
  }

  // ------------------------------------------------------------ billing

  function initBilling() {
    function kindBadge(kind) {
      const map = {
        usage: [t("Usage"), ""],
        bonus: [t("Welcome credit"), "ok"],
        voucher: [t("Voucher"), "ok"],
        affiliate: [t("Referral"), "ok"],
        adjustment: [t("Adjustment"), "warn"],
      };
      const entry = map[kind] || [kind || t("Adjustment"), ""];
      return `<span class="badge ${entry[1]}">${esc(entry[0])}</span>`;
    }

    async function load() {
      try {
        const data = await papi("/billing");
        $("b-balance").textContent = money(data.balance_usd);
        $("b-balance-h").innerHTML = data.low_balance
          ? `<span style="color:var(--err);font-weight:600">${esc(t("Low balance — redeem a voucher to keep calling the API."))}</span>`
          : esc(t("Prepaid credit for API usage"));
        const m = data.totals.this_month;
        $("b-month").textContent = money(m.cost_usd);
        $("b-month-h").textContent = tn("{n} request this month", "{n} requests this month", m.requests, { n: fmtInt(m.requests) });
        const a = data.totals.all_time;
        $("b-all").textContent = money(a.cost_usd);
        $("b-all-h").textContent = tn("{n} request all time", "{n} requests all time", a.requests, { n: fmtInt(a.requests) });
        $("b-credit").textContent = money(data.totals.credited_usd);

        $("b-keys").innerHTML = data.keys.length
          ? data.keys
              .map((k) => {
                let quotaText = t("unlimited");
                let bar = "";
                if (k.quota_usd > 0) {
                  const p = Math.min(100, (k.used_usd / k.quota_usd) * 100);
                  quotaText = money(k.quota_usd);
                  bar = `<div class="bar ${p >= 90 ? "hot" : ""}" style="margin-top:4px"><span style="width:${p.toFixed(1)}%"></span></div>`;
                }
                return `<tr>
                  <td><strong>${esc(k.name)}</strong></td>
                  <td class="num">${esc(money(k.used_usd))}</td>
                  <td class="num">${esc(quotaText)}${bar}</td>
                  <td><span class="badge ${k.enabled ? "ok" : "err"}"><span class="dot"></span>${esc(k.enabled ? t("Active") : t("Disabled"))}</span></td>
                </tr>`;
              })
              .join("")
          : `<tr><td colspan="4" class="empty">${esc(t("No API keys yet."))} <a href="/dashboard/keys">${esc(t("Create one →"))}</a></td></tr>`;

        $("b-txns").innerHTML = data.transactions.length
          ? data.transactions
              .map(
                (txn) => `<tr>
                  <td class="sub nowrap" title="${esc(fmtDate(txn.ts))}">${esc(fmtAgo(txn.ts))}</td>
                  <td>${kindBadge(txn.kind)}</td>
                  <td>${esc(txn.description || "—")}</td>
                  <td class="num ${txn.amount_usd > 0 ? "amt-pos" : txn.amount_usd < 0 ? "amt-neg" : ""}">${esc(signedMoney(txn.amount_usd))}</td>
                  <td class="num">${esc(money(txn.balance_after))}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="5" class="empty">${esc(t("No transactions yet. Usage charges and voucher redemptions will appear here."))}</td></tr>`;

        const side = $("side-balance");
        if (side) side.textContent = money(data.balance_usd);
      } catch (err) {
        toast(err.message, "err");
      }
    }

    $("voucher-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const code = $("v-code").value.trim();
      if (!code) return;
      const btn = $("v-redeem");
      btn.disabled = true;
      try {
        const res = await papi("/billing/redeem", { method: "POST", body: { code: code } });
        toast(res.message || t("Voucher redeemed"), "ok");
        $("v-code").value = "";
        await load();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    });

    load();
  }

  // ------------------------------------------------------------ status

  function initStatus() {
    const gauge = $("s-gauge");
    const gaugeLen = 2 * Math.PI * 52;

    function renderHeartbeat(buckets) {
      const el = $("s-heartbeat");
      if (!el) return;
      const data = buckets || [];
      if (!data.length) {
        el.innerHTML = `<div class="status-heartbeat-empty">${esc(t("No requests recorded in this window yet."))}</div>`;
        return;
      }
      const max = Math.max(1, ...data.map((b) => b.ok + b.err));
      el.innerHTML = data
        .map((b) => {
          const total = b.ok + b.err;
          const h = total ? Math.max(9, Math.round((total / max) * 100)) : 4;
          const errPct = total ? Math.round((b.err / total) * 100) : 0;
          const cls = !total ? "zero" : b.err === 0 ? "ok" : b.ok / total >= 0.9 ? "warn" : "err";
          const hour = new Date(b.t).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
          const label = t("{ok} ok · {err} errors", { ok: fmtInt(b.ok), err: fmtInt(b.err) });
          return `<span class="hb-bar ${cls}" style="--h:${h}%" title="${esc(hour + " · " + label)}" aria-label="${esc(hour + " · " + label)}"><i style="height:${errPct}%"></i></span>`;
        })
        .join("");
    }

    async function load() {
      try {
        const d = await papi("/status");
        const overall = d.overall || "operational";
        const hero = $("s-hero");
        if (hero) hero.className = "status-console " + overall;
        $("s-orb").className = "status-orb " + overall;
        $("s-label").textContent = t(d.status_label);
        $("s-updated").textContent = t("Updated {when} · {hours}h rolling window", { when: fmtDate(d.updated_at), hours: d.window_hours });
        $("s-req").textContent = fmtInt(d.totals.requests);
        $("s-err").textContent = fmtInt(d.totals.errors);
        $("s-rate").textContent = pct(d.totals.success_rate);
        $("s-lat").textContent = d.totals.requests ? fmtInt(d.totals.avg_latency_ms) + " ms" : "—";
        $("s-tok").textContent = fmtCompact(d.totals.tokens);

        if (gauge) {
          const rate = d.totals.success_rate === null || d.totals.success_rate === undefined ? 0 : d.totals.success_rate;
          const clamped = Math.max(0, Math.min(1, rate));
          gauge.style.strokeDasharray = gaugeLen.toFixed(2);
          gauge.style.strokeDashoffset = (gaugeLen * (1 - clamped)).toFixed(2);
        }

        renderHeartbeat(d.buckets);

        const models = d.models || [];
        const maxReq = Math.max(1, ...models.map((m) => m.requests || 0));
        const maxLat = Math.max(1, ...models.map((m) => m.avg_latency_ms || 0));
        const countEl = $("s-model-count");
        if (countEl) {
          countEl.textContent = tn("{n} model tracked", "{n} models tracked", models.length, { n: fmtInt(models.length) });
        }
        $("s-models").innerHTML = models.length
          ? models
              .map((m) => {
                const cls = m.status === "operational" ? "ok" : m.status === "degraded" ? "warn" : "err";
                const ratePct = Math.max(0, Math.min(100, (Number(m.success_rate) || 0) * 100));
                const reqPct = Math.max(6, Math.round(((m.requests || 0) / maxReq) * 100));
                const latPct = Math.max(4, Math.round(((m.avg_latency_ms || 0) / maxLat) * 100));
                return `<tr>
                  <td class="mono status-model-name">${esc(m.model)}</td>
                  <td>${statusBadge(m.status, m.status_label)}</td>
                  <td class="num"><div class="rel-cell"><span>${fmtInt(m.requests)}</span><i class="rel-bar accent"><b style="width:${reqPct}%"></b></i></div></td>
                  <td class="num"><div class="rel-cell"><span>${pct(m.success_rate)}</span><i class="rel-bar ${cls}"><b style="width:${ratePct}%"></b></i></div></td>
                  <td class="num"><div class="rel-cell"><span>${fmtInt(m.avg_latency_ms)} ms</span><i class="rel-bar lat"><b style="width:${latPct}%"></b></i></div></td>
                </tr>`;
              })
              .join("")
          : `<tr><td colspan="5" class="empty">${esc(t("No model traffic in the last 24 hours."))}</td></tr>`;

        $("s-cap-models").textContent = fmtInt(d.capacity.models_available);
        $("s-cap-providers").textContent = fmtInt(d.capacity.providers_available);
        $("s-cap-channels").textContent = t("{enabled} of {total}", { enabled: fmtInt(d.capacity.channels_enabled), total: fmtInt(d.capacity.channels_total) });
        const capBar = $("s-cap-bar");
        if (capBar) {
          const ratio = d.capacity.channels_total ? d.capacity.channels_enabled / d.capacity.channels_total : 0;
          capBar.style.width = Math.max(0, Math.min(100, Math.round(ratio * 100))) + "%";
        }

        const providers = d.providers || [];
        const degraded = d.providers_degraded || [];
        const providerCount = $("s-provider-count");
        if (providerCount) {
          providerCount.textContent = `${fmtInt(d.providers_total - degraded.length)}/${fmtInt(d.providers_total)}`;
          providerCount.className = "badge " + (degraded.length ? "warn" : d.providers_total ? "ok" : "");
        }
        if (!providers.length) {
          $("s-degraded").innerHTML = `<span class="sub">${esc(t("No providers connected yet."))}</span>`;
        } else {
          $("s-degraded").innerHTML = providers
            .map((p) => {
              const cls = p.status === "operational" ? "ok" : p.status === "degraded" ? "warn" : "err";
              const traffic = p.requests_24h
                ? t("{n} req · {rate} · {ms} ms", { n: fmtInt(p.requests_24h), rate: pct(p.success_rate_24h), ms: fmtInt(p.avg_latency_ms) })
                : t("No traffic in the last 24 hours");
              return `<div class="status-provider-row">
                <span class="provider-dot ${cls}" aria-hidden="true"></span>
                <div class="status-provider-main">
                  <strong>${esc(p.name)}</strong>
                  <span class="sub">${esc(traffic)}</span>
                </div>
                <span class="badge ${cls}"><span class="dot"></span>${esc(t(p.status_label))}</span>
              </div>`;
            })
            .join("");
        }

        const errors = d.recent_errors || [];
        if (!errors.length) {
          $("s-errors").innerHTML = `<div class="status-error-empty"><svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-circle-check"/></svg><span>${esc(t("No errors in the last 24 hours."))}</span></div>`;
        } else {
          $("s-errors").innerHTML = errors
            .map(
              (e) => `<div class="status-error-row">
                <span class="status-error-code mono">${esc(String(e.status_code || t("Error")))}</span>
                <div class="status-error-main">
                  <strong class="mono">${esc(e.model)}</strong>
                  <span class="sub">${esc(fmtAgo(e.ts))} · ${fmtInt(e.latency_ms)} ms</span>
                </div>
              </div>`
            )
            .join("");
        }
      } catch (err) {
        toast(err.message, "err");
      }
    }
    $("s-refresh").addEventListener("click", load);
    load();
  }

  // ------------------------------------------------------------ providers

  function initProviders() {
    async function load() {
      try {
        const data = await papi("/providers");
        const rows = data.providers || [];
        const grid = $("pr-grid");
        if (!rows.length) {
          grid.innerHTML = `<div class="card card-pad" style="grid-column:1/-1"><div class="empty">${esc(t("No providers are connected yet. Check back soon."))}</div></div>`;
          return;
        }
        grid.innerHTML = rows
          .map((p) => {
            const cls = p.status === "operational" ? "ok" : p.status === "degraded" ? "warn" : "err";
            const models = p.models || [];
            const shown = models.slice(0, 6).map((m) => `<span class="chip">${esc(m)}</span>`).join("");
            const more = models.length > 6 ? `<span class="chip">${esc(t("+{n} more", { n: models.length - 6 }))}</span>` : "";
            const req = p.requests_24h;
            const traffic = req
              ? tn("{n} request in 24h · {rate} success · {ms} ms avg", "{n} requests in 24h · {rate} success · {ms} ms avg", req, { n: fmtInt(req), rate: pct(p.success_rate_24h), ms: fmtInt(p.avg_latency_ms) })
              : t("No traffic in the last 24 hours");
            return `<div class="card card-pad provider-card">
              <div class="provider-head">
                <div>
                  <h3>${esc(p.name)}</h3>
                  <div class="sub">${esc(tn("{n} model", "{n} models", p.model_count, { n: fmtInt(p.model_count) }))}${p.free_count ? ` · ${esc(t("{n} free", { n: fmtInt(p.free_count) }))}` : ""}</div>
                </div>
                <span class="badge ${cls}"><span class="dot"></span>${esc(t(p.status_label))}</span>
              </div>
              <div class="chips provider-models">${shown}${more}</div>
              <div class="provider-prices">
                <div><span class="sub">${esc(t("From / 1M input"))}</span><strong>${p.model_count ? esc(price(p.min_input)) : "—"}</strong></div>
                <div><span class="sub">${esc(t("From / 1M output"))}</span><strong>${p.model_count ? esc(price(p.min_output)) : "—"}</strong></div>
              </div>
              <div class="provider-foot sub">${traffic}</div>
            </div>`;
          })
          .join("");
      } catch (err) {
        toast(err.message, "err");
      }
    }
    $("pr-refresh").addEventListener("click", load);
    load();
  }

  // ------------------------------------------------------------ affiliate

  function initAffiliate() {
    let link = "";
    let code = "";

    async function copyLink() {
      if (link) copyText(link);
    }
    async function copyCode() {
      if (code) copyText(code);
    }

    ["aff-copy-link", "aff-copy-link-2"].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener("click", copyLink);
    });
    ["aff-copy-code", "aff-copy-code-2"].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener("click", copyCode);
    });

    async function load() {
      try {
        const data = await papi("/affiliate");
        code = data.code;
        link = window.location.origin + data.link_path;
        $("aff-link").value = link;
        $("aff-code").value = code;
        $("aff-rate").textContent = data.rate_pct > 0 ? `${data.rate_pct}%` : t("commission");
        $("aff-disabled").hidden = data.enabled;
        $("aff-referrals").textContent = fmtInt(data.stats.referrals);
        $("aff-referrals-h").textContent = t("{n} joined in the last 30 days", { n: fmtInt(data.stats.new_30d) });
        $("aff-active").textContent = fmtInt(data.stats.active);
        $("aff-active-h").textContent = data.stats.referrals
          ? t("{pct}% in good standing", { pct: Math.round((data.stats.active / data.stats.referrals) * 100) })
          : t("Accounts in good standing");
        $("aff-earned").textContent = money(data.stats.earned_usd);
        $("aff-earned-30").textContent = money(data.stats.earned_30d);
        $("aff-spend-30").textContent = t("{amount} referred spend", { amount: money(data.stats.referred_spend_30d) });

        $("aff-rows").innerHTML = data.referrals.length
          ? data.referrals
              .map(
                (r) => `<tr>
                  <td><strong>${esc(r.username)}</strong></td>
                  <td class="sub nowrap" title="${esc(fmtDate(r.joined_at))}">${esc(fmtDate(r.joined_at))}</td>
                  <td><span class="badge ${r.status === "active" ? "ok" : "err"}"><span class="dot"></span>${esc(
                    r.status === "active" ? t("Active") : r.status
                  )}</span></td>
                  <td class="num">${fmtInt(r.requests_30d)}</td>
                  <td class="num">${esc(money(r.spend_30d))}</td>
                  <td class="num amt-pos">${esc(money(r.earned_usd))}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="6" class="empty">${esc(t("No referrals yet. Share your invite link to start earning."))}</td></tr>`;

        $("aff-txns").innerHTML = data.commissions.length
          ? data.commissions
              .map(
                (txn) => `<tr>
                  <td class="sub nowrap" title="${esc(fmtDate(txn.ts))}">${esc(fmtAgo(txn.ts))}</td>
                  <td>${esc(txn.description || t("Referral commission"))}</td>
                  <td class="num amt-pos">+${esc(money(txn.amount_usd))}</td>
                  <td class="num">${esc(money(txn.balance_after))}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="4" class="empty">${esc(t("Commissions will appear here as your referrals use the API."))}</td></tr>`;
      } catch (err) {
        toast(err.message, "err");
      }
    }

    load();
  }

  // ------------------------------------------------------------ account

  function initAccount() {
    let hasPassword = true;
    let profile = null;
    let avatarBusy = false;

    function applyHasPassword(value) {
      hasPassword = !!value;
      const field = $("a-current-field");
      if (field) field.style.display = hasPassword ? "" : "none";
      const input = $("a-current");
      if (input) input.required = hasPassword;
      const btn = $("a-pw-save");
      if (btn) btn.textContent = hasPassword ? t("Update password") : t("Set password");
      const badge = $("a-pw-badge");
      if (badge) {
        badge.className = "badge " + (hasPassword ? "ok" : "warn");
        badge.innerHTML = `<span class="dot"></span>${esc(hasPassword ? t("Set") : t("Not set"))}`;
      }
      const sub = $("a-pw-method-sub");
      if (sub) {
        sub.textContent = hasPassword
          ? t("Sign in with your username or email and password.")
          : t("No password set yet. Add one below to sign in without an email code.");
      }
    }

    function initialsFor(me) {
      const source = (me.name || me.username || "?").trim();
      const parts = source.split(/\s+/).filter(Boolean);
      if (parts.length > 1) return (parts[0][0] + parts[1][0]).toUpperCase();
      return (source.slice(0, 1) || "?").toUpperCase();
    }

    function hueFor(me) {
      const seed = me.username || me.name || "";
      let h = 0;
      for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) % 360;
      return h;
    }

    function paintAvatar(me) {
      const url = me.avatar || "";
      const box = $("a-avatar");
      if (box) box.style.setProperty("--hue", hueFor(me));
      const img = $("a-avatar-img");
      const initials = $("a-avatar-initials");
      if (img && initials) {
        if (url) {
          img.src = url;
          img.hidden = false;
          initials.hidden = true;
        } else {
          img.removeAttribute("src");
          img.hidden = true;
          initials.hidden = false;
          initials.textContent = initialsFor(me);
        }
      }
      const remove = $("a-avatar-remove");
      if (remove) remove.hidden = !url;
      const side = $("side-avatar");
      if (side) {
        side.style.setProperty("--hue", hueFor(me));
        side.innerHTML = url ? `<img src="${esc(url)}" alt="">` : esc(initialsFor(me));
      }
    }

    function updateBioCount() {
      const bio = $("a-bio");
      const count = $("a-bio-count");
      if (bio && count) count.textContent = `${Array.from(bio.value).length} / 280`;
    }

    function renderProfile(me, keepForm) {
      profile = me;
      const name = me.name || me.username || "";
      if ($("a-username")) $("a-username").value = me.username || "";
      if ($("a-email")) $("a-email").value = me.email || "";
      if (!keepForm) {
        $("a-name").value = name;
        $("a-bio").value = me.bio || "";
        updateBioCount();
      }
      $("a-profile-name").textContent = name;
      $("a-profile-handle").textContent = "@" + (me.username || "");
      $("a-profile-email").textContent = me.email || "";
      const bio = $("a-profile-bio");
      if (bio) {
        bio.textContent = me.bio || "";
        bio.hidden = !me.bio;
      }
      const active = me.status === "active";
      $("a-profile-status").className = `badge ${active ? "ok" : "err"}`;
      $("a-profile-status").innerHTML = `<span class="dot"></span>${esc(active ? t("Active") : me.status)}`;
      const since = fmtDate(me.created_at);
      const lastLogin = me.last_login_at ? fmtDate(me.last_login_at) : t("Never");
      $("a-profile-since").textContent = since;
      $("a-profile-login").textContent = lastLogin;
      $("a-since").textContent = since;
      $("a-last-login").textContent = lastLogin;
      $("a-status").innerHTML = `<span class="badge ${active ? "ok" : "err"}"><span class="dot"></span>${esc(
        active ? t("Active") : me.status
      )}</span>`;
      $("a-balance").textContent = money(me.balance_usd);
      const stats = me.stats || {};
      $("a-stat-keys").textContent = fmtInt(stats.keys || 0);
      $("a-stat-reqs").textContent = fmtInt(stats.requests || 0);
      $("a-stat-spend").textContent = money(stats.spend_usd || 0);
      $("a-stat-balance").textContent = money(me.balance_usd);
      const sideBalance = $("side-balance");
      if (sideBalance) sideBalance.textContent = money(me.balance_usd);
      const sideName = $("side-user-name");
      if (sideName) sideName.textContent = name;
      paintAvatar(me);
    }

    async function loadMe() {
      try {
        renderProfile(await papi("/me"));
        applyHasPassword(!!profile.has_password);
      } catch (err) {
        toast(err.message, "err");
      }
    }

    async function saveAvatar(value) {
      if (!profile || avatarBusy) return;
      avatarBusy = true;
      const btn = $("a-avatar-btn");
      if (btn) btn.disabled = true;
      try {
        const me = await papi("/me", {
          method: "PUT",
          body: { name: profile.name, bio: profile.bio || "", avatar: value },
        });
        renderProfile(me, true);
        toast(t("Profile updated"), "ok");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        avatarBusy = false;
        if (btn) btn.disabled = false;
      }
    }

    function pickedAvatar(file) {
      if (!file) return;
      if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) {
        toast(t("Choose a PNG, JPEG, WebP or GIF image."), "err");
        return;
      }
      if (file.size > 8 * 1024 * 1024) {
        toast(t("That image is too large."), "err");
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => toast(t("Could not read that image."), "err");
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => toast(t("Could not read that image."), "err");
        img.onload = () => {
          try {
            const size = 256;
            const canvas = document.createElement("canvas");
            canvas.width = size;
            canvas.height = size;
            const ctx = canvas.getContext("2d");
            const w = img.naturalWidth || size;
            const h = img.naturalHeight || size;
            const side = Math.min(w, h);
            const sx = Math.max(0, (w - side) / 2);
            const sy = Math.max(0, (h - side) / 2);
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, size, size);
            ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
            saveAvatar(canvas.toDataURL("image/jpeg", 0.86));
          } catch (err) {
            toast(t("Could not read that image."), "err");
          }
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    }

    if ($("a-avatar-btn") && $("a-avatar-file")) {
      $("a-avatar-btn").addEventListener("click", () => $("a-avatar-file").click());
      $("a-avatar-file").addEventListener("change", (event) => {
        const input = event.target;
        pickedAvatar(input.files && input.files[0]);
        input.value = "";
      });
      $("a-avatar-remove").addEventListener("click", () => saveAvatar(""));
    }
    if ($("a-bio")) $("a-bio").addEventListener("input", updateBioCount);

    $("profile-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = $("a-name").value.trim();
      const bio = $("a-bio").value.trim();
      if (!name) {
        toast(t("Display name can't be empty"), "err");
        return;
      }
      const btn = $("a-save");
      btn.disabled = true;
      try {
        const me = await papi("/me", { method: "PUT", body: { name: name, bio: bio } });
        renderProfile(me);
        toast(t("Profile updated"), "ok");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    });

    $("pw-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const current = hasPassword ? $("a-current").value : "";
      const next = $("a-new").value;
      const confirm = $("a-confirm").value;
      if (next !== confirm) {
        toast(t("New passwords don't match"), "err");
        return;
      }
      if (next.length < 8) {
        toast(t("New password must be at least 8 characters"), "err");
        return;
      }
      const btn = $("a-pw-save");
      const wasNew = !hasPassword;
      btn.disabled = true;
      try {
        await papi("/password", { method: "POST", body: { current: current, new: next } });
        $("a-current").value = "";
        $("a-new").value = "";
        $("a-confirm").value = "";
        if (wasNew) applyHasPassword(true);
        toast(wasNew ? t("Password set") : t("Password updated"), "ok");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    });

    loadMe();
  }

  // ------------------------------------------------------------ boot

  const pages = {
    overview: initOverview,
    keys: initKeys,
    playground: initPlayground,
    usage: initUsage,
    billing: initBilling,
    affiliate: initAffiliate,
    status: initStatus,
    providers: initProviders,
    account: initAccount,
  };

  if (typeof pages[page] === "function") pages[page]();

  refreshBalance().catch(() => {});
})();
