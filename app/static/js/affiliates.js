(function () {
  "use strict";
  const { t, api, esc, toast, fmtInt, fmtUsd, fmtDate, fmtAgo } = window.GW;
  const $ = (id) => document.getElementById(id);

  async function load() {
    try {
      const data = await api("/affiliates");
      $("af-status").innerHTML = data.enabled
        ? `<span class="badge ok"><span class="dot"></span>${esc(t("Active"))}</span>`
        : `<span class="badge err"><span class="dot"></span>${esc(t("Paused"))}</span>`;
      $("af-rate").textContent = t("{rate}% commission on referred usage", { rate: data.rate_pct });
      $("af-referrers").textContent = fmtInt(data.totals.referrers);
      $("af-referrals").textContent = fmtInt(data.totals.referrals);
      $("af-earned").textContent = fmtUsd(data.totals.earned_usd);

      $("af-rows").innerHTML = data.affiliates.length
        ? data.affiliates
            .map(
              (a) => `<tr>
                <td><strong>${esc(a.username)}</strong><div class="sub nowrap">${esc(t("joined {date}", { date: fmtDate(a.joined_at) }))}</div></td>
                <td><span class="mono">${esc(a.code || "—")}</span></td>
                <td class="num">${fmtInt(a.referrals)}</td>
                <td class="num">${fmtInt(a.active)}</td>
                <td class="num">${esc(fmtUsd(a.earned_usd))}</td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="5" class="empty">${esc(t("No referrals yet. Customers can share their links from the portal."))}</td></tr>`;

      $("af-recent").innerHTML = data.recent.length
        ? data.recent
            .map(
              (c) => `<tr>
                <td class="sub nowrap" title="${esc(fmtDate(c.ts))}">${esc(fmtAgo(c.ts))}</td>
                <td>${esc(c.username)}</td>
                <td class="sub">${esc(c.description || t("Referral commission"))}</td>
                <td class="num">${esc(fmtUsd(c.amount_usd))}</td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="4" class="empty">${esc(t("No commissions have been paid yet."))}</td></tr>`;
    } catch (err) {
      toast(err.message, "err");
    }
  }

  load();
})();
