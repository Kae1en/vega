(function () {
  "use strict";
  const { t, api, esc, toast, fmtInt, fmtCompact, fmtUsd, fmtAgo } = window.GW;
  const LOCALE = window.GW_LANG || undefined;
  const $ = (id) => document.getElementById(id);

  function drawChart(stats) {
    const data = stats.buckets;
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
    for (let i = 0; i <= 4; i++) {
      const y = T + innerH - (innerH * i) / 4;
      svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y}" y2="${y}"/>`;
      svg += `<text class="tick" x="${L - 6}" y="${y + 4}" text-anchor="end">${fmtCompact((niceMax * i) / 4)}</text>`;
    }
    const every = Math.ceil(data.length / 8);
    data.forEach((b, i) => {
      const x = L + slot * i + (slot - bw) / 2;
      const hOk = (b.ok / niceMax) * innerH;
      const hErr = (b.err / niceMax) * innerH;
      const when = new Date(b.t);
      const label = stats.daily
        ? when.toLocaleDateString(LOCALE, { month: "short", day: "numeric" })
        : when.toLocaleTimeString(LOCALE, { hour: "numeric" });
      const tip = `${stats.daily ? when.toLocaleDateString(LOCALE) : when.toLocaleString(LOCALE)} — ${t("{ok} ok, {errors} errors", { ok: b.ok, errors: b.err })}`;
      if (hOk > 0) svg += `<rect class="b-ok" x="${x}" y="${T + innerH - hOk - hErr}" width="${bw}" height="${hOk}" rx="2"><title>${esc(tip)}</title></rect>`;
      if (hErr > 0) svg += `<rect class="b-err" x="${x}" y="${T + innerH - hErr}" width="${bw}" height="${hErr}" rx="2"><title>${esc(tip)}</title></rect>`;
      if (hOk === 0 && hErr === 0) svg += `<rect x="${x}" y="${T}" width="${bw}" height="${innerH}" fill="transparent"><title>${esc(tip)}</title></rect>`;
      if (i % every === 0) svg += `<text class="tick" x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">${esc(label)}</text>`;
    });
    $("chart").innerHTML = svg + "</svg>";
  }

  function renderStats(s) {
    const tot = s.totals;
    $("s-req").textContent = fmtInt(tot.requests);
    $("s-req-h").textContent = t("{ok} ok · {errors} failed", { ok: fmtInt(tot.ok), errors: fmtInt(tot.errors) });
    $("s-tok").textContent = fmtCompact(tot.prompt_tokens + tot.completion_tokens);
    $("s-tok-h").textContent = t("{input} in · {output} out", { input: fmtCompact(tot.prompt_tokens), output: fmtCompact(tot.completion_tokens) });
    $("s-cost").textContent = fmtUsd(tot.cost_usd);
    $("s-lat").textContent = tot.requests ? fmtInt(tot.avg_latency_ms) + " ms" : "—";
    $("s-lat-h").textContent = t("{channels_active}/{channels_total} channels enabled · {tokens_active}/{tokens_total} keys active", {
      channels_active: s.channels_active,
      channels_total: s.channels_total,
      tokens_active: s.tokens_active,
      tokens_total: s.tokens_total,
    });

    const top = $("top-models");
    $("top-sub").textContent = s.top_models.length ? t("by requests") : "";
    top.innerHTML = s.top_models.length
      ? s.top_models.map((m) => `<tr><td class="mono">${esc(m.model)}</td><td class="num">${fmtInt(m.requests)} ${esc(t("req"))}</td><td class="num sub">${fmtCompact(m.tokens)} ${esc(t("tok"))}</td></tr>`).join("")
      : `<tr><td class="empty">${esc(t("No traffic in this window yet."))}</td></tr>`;
  }

  async function renderHealth() {
    const rows = await api("/channels");
    $("health").innerHTML = rows.length
      ? rows.map((c) => {
          let badge = c.enabled ? `<span class="badge ok"><span class="dot"></span>${esc(t("Enabled"))}</span>` : `<span class="badge err"><span class="dot"></span>${esc(t("Disabled"))}</span>`;
          if (c.enabled && c.consecutive_failures > 0) badge = `<span class="badge warn"><span class="dot"></span>${esc(t("{n} fails in a row", { n: c.consecutive_failures }))}</span>`;
          const test = c.last_test_at
            ? `<span class="badge ${c.last_test_ok ? "ok" : "err"}">${esc(c.last_test_ok ? t("OK") : t("Failed"))}</span> <span class="sub">${esc(fmtAgo(c.last_test_at))}</span>`
            : `<span class="sub">${esc(t("never tested"))}</span>`;
          return `<tr><td><strong>${esc(c.name)}</strong><div class="sub mono">${esc(c.base_url)}</div></td><td>${badge}</td><td class="num">${c.priority}</td><td class="num">${fmtInt(c.total_requests)}</td><td class="num">${fmtInt(c.total_failures)}</td><td>${test}</td></tr>`;
        }).join("")
      : `<tr><td colspan="6" class="empty">${esc(t("No channels yet."))} <a href="/admin/channels">${esc(t("Add your first one →"))}</a></td></tr>`;
  }

  async function load() {
    try {
      const [stats] = await Promise.all([api("/stats?hours=" + $("range").value), renderHealth()]);
      renderStats(stats);
      drawChart(stats);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  $("range").addEventListener("change", load);
  $("refresh").addEventListener("click", load);
  load();
})();
