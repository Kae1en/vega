(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, fmtUsd, fmtDate, debounce } = window.GW;
  const LOCALE = window.GW_LANG || undefined;
  const $ = (id) => document.getElementById(id);
  const PAGE_SIZE = 50;

  let page = 1;
  let total = 0;
  let items = [];

  function query() {
    const p = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    const map = { model: "q-model", token: "q-token", channel: "q-channel", q: "q-text", status: "q-status" };
    Object.entries(map).forEach(([key, id]) => {
      const v = $(id).value.trim();
      if (v) p.set(key, v);
    });
    return p.toString();
  }

  function detailText(r) {
    const lines = [
      `id ${r.id}   endpoint /v1/${r.endpoint || "?"}   stream ${r.stream}   attempts ${r.attempts}   ip ${r.client_ip || "?"}`,
      `model ${r.model}${r.upstream_model && r.upstream_model !== r.model ? "  ->  upstream " + r.upstream_model : ""}`,
      `tokens ${r.prompt_tokens} in / ${r.completion_tokens} out${r.estimated ? "  (estimated, upstream sent no usage)" : ""}`,
      `latency ${r.latency_ms} ms${r.ttfb_ms != null ? "   first byte " + r.ttfb_ms + " ms" : ""}`,
    ];
    if (r.error) lines.push("", r.error);
    return lines.join("\n");
  }

  function render() {
    $("rows").innerHTML = items.length
      ? items.map((r) => {
          const status = r.success
            ? `<span class="badge ok">${r.status_code}</span>`
            : `<span class="badge err">${r.status_code || "ERR"}</span>`;
          const retry = r.attempts > 1 ? ` <span class="badge warn" title="${esc(t("Tried {n} channels", { n: r.attempts }))}">×${r.attempts}</span>` : "";
          return `<tr data-id="${r.id}" style="cursor:pointer">
            <td class="nowrap sub">${esc(fmtDate(r.ts))}</td>
            <td>${esc(r.token_name || "—")}</td>
            <td class="mono">${esc(r.model || "—")}${r.stream ? ` <span class="badge">${esc(t("stream"))}</span>` : ""}</td>
            <td>${esc(r.channel_name || "—")}</td>
            <td class="nowrap">${status}${retry}</td>
            <td class="num nowrap">${fmtInt(r.prompt_tokens)} / ${fmtInt(r.completion_tokens)}${r.estimated ? ` <span class="sub" title="${esc(t("Estimated"))}">~</span>` : ""}</td>
            <td class="num nowrap">${esc(fmtUsd(r.cost_usd))}</td>
            <td class="num nowrap">${fmtInt(r.latency_ms)} ms</td>
          </tr>`;
        }).join("")
      : `<tr><td colspan="8" class="empty">${esc(t("No requests match."))}</td></tr>`;

    const first = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
    $("range-label").textContent = t("{from}–{to} of {total}", { from: fmtInt(first), to: fmtInt(Math.min(page * PAGE_SIZE, total)), total: fmtInt(total) });
    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    $("page-label").textContent = t("Page {page} / {pages}", { page: page, pages: pages });
    $("prev").disabled = page <= 1;
    $("next").disabled = page >= pages;
  }

  async function load() {
    try {
      const res = await api("/logs?" + query());
      total = res.total;
      items = res.items;
      const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
      if (page > pages) {
        page = pages;
        return load();
      }
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  const reload = debounce(() => { page = 1; load(); }, 300);
  ["q-model", "q-token", "q-channel", "q-text"].forEach((id) => $(id).addEventListener("input", reload));
  $("q-status").addEventListener("change", reload);
  $("refresh").addEventListener("click", load);
  $("prev").addEventListener("click", () => { if (page > 1) { page--; load(); } });
  $("next").addEventListener("click", () => { page++; load(); });

  $("rows").addEventListener("click", (event) => {
    const tr = event.target.closest("tr[data-id]");
    if (!tr) return;
    const next = tr.nextElementSibling;
    if (next && next.classList.contains("detail")) {
      next.remove();
      return;
    }
    const row = items.find((r) => r.id === parseInt(tr.dataset.id, 10));
    if (!row) return;
    const detail = document.createElement("tr");
    detail.className = "detail";
    detail.innerHTML = `<td colspan="8">${esc(detailText(row))}</td>`;
    tr.after(detail);
  });

  $("purge").addEventListener("click", async () => {
    const answer = prompt(t("Delete request logs older than how many days?\nEnter 0 to delete ALL logs."), "30");
    if (answer === null) return;
    const days = parseInt(answer, 10);
    if (!Number.isFinite(days) || days < 0) {
      toast(t("Enter a whole number of days"), "err");
      return;
    }
    if (days === 0 && !confirm(t("Delete every request log? This cannot be undone."))) return;
    try {
      const res = await api("/logs/purge", { method: "POST", body: { days } });
      toast(tn("Deleted {n} log row", "Deleted {n} log rows", res.deleted, { n: fmtInt(res.deleted) }), "ok");
      page = 1;
      await load();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  load();
})();
