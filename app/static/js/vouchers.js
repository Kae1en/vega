(function () {
  "use strict";
  const { t, api, esc, toast, fmtInt, fmtUsd, fmtDate, openModal, closeModal, copyText } = window.GW;
  const $ = (id) => document.getElementById(id);

  let vouchers = [];

  function statusBadge(v) {
    if (v.expired) return `<span class="badge err"><span class="dot"></span>${esc(t("Expired"))}</span>`;
    if (v.exhausted) return `<span class="badge"><span class="dot"></span>${esc(t("Used up"))}</span>`;
    return `<span class="badge ok"><span class="dot"></span>${esc(t("Active"))}</span>`;
  }

  function render() {
    const active = vouchers.filter((v) => !v.expired && !v.exhausted);
    $("v-total").textContent = fmtInt(vouchers.length);
    $("v-active").textContent = fmtInt(active.length);
    $("v-uses").textContent = fmtInt(vouchers.reduce((sum, v) => sum + v.uses, 0));
    $("v-value").textContent = fmtUsd(vouchers.reduce((sum, v) => sum + v.amount_usd * v.max_uses, 0));
    $("rows").innerHTML = vouchers.length
      ? vouchers
          .map(
            (v) => `<tr data-id="${v.id}">
              <td><span class="mono"><strong>${esc(v.code)}</strong></span></td>
              <td class="sub">${esc(v.note || "—")}</td>
              <td class="num">${esc(fmtUsd(v.amount_usd))}</td>
              <td>${fmtInt(v.uses)} / ${fmtInt(v.max_uses)}</td>
              <td class="sub nowrap">${v.expires_at ? esc(fmtDate(v.expires_at)) : esc(t("Never"))}</td>
              <td>${statusBadge(v)}</td>
              <td><div class="actions">
                <button class="btn sm" data-act="copy">${esc(t("Copy"))}</button>
                <button class="btn sm danger" data-act="delete">${esc(t("Delete"))}</button>
              </div></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="empty">${esc(t("No vouchers yet. Create one to let customers top up their balance."))}</td></tr>`;
  }

  async function load() {
    try {
      vouchers = await api("/vouchers");
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  $("add").addEventListener("click", () => {
    $("voucher-form").reset();
    $("f-amount").value = "5";
    $("f-max").value = "1";
    openModal("voucher-modal");
  });

  $("voucher-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const btn = $("save");
    btn.disabled = true;
    try {
      const created = await api("/vouchers", {
        method: "POST",
        body: {
          code: $("f-code").value.trim(),
          amount_usd: parseFloat($("f-amount").value) || 0,
          max_uses: parseInt($("f-max").value, 10) || 1,
          expires_at: $("f-exp").value || null,
          note: $("f-note").value.trim(),
        },
      });
      closeModal("voucher-modal");
      toast(t("Voucher {code} created", { code: created.code }), "ok");
      await load();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("rows").addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const id = parseInt(btn.closest("tr").dataset.id, 10);
    const voucher = vouchers.find((v) => v.id === id);
    if (!voucher) return;
    try {
      if (btn.dataset.act === "copy") {
        copyText(voucher.code);
      } else if (btn.dataset.act === "delete") {
        if (!confirm(t('Delete voucher "{code}"? {uses} redemption(s) already applied will stay on customer ledgers.', { code: voucher.code, uses: voucher.uses }))) return;
        await api("/vouchers/" + id, { method: "DELETE" });
        toast(t("Voucher deleted"), "ok");
        await load();
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  load();
})();
