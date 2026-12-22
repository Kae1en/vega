(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, fmtUsd, fmtDate, fmtAgo, openModal, closeModal, debounce } = window.GW;
  const $ = (id) => document.getElementById(id);

  function kindEntry(kind) {
    const map = {
      usage: [t("Usage"), ""],
      bonus: [t("Welcome credit"), "ok"],
      voucher: [t("Voucher"), "ok"],
      affiliate: [t("Referral"), "ok"],
      adjustment: [t("Adjustment"), "warn"],
    };
    return map[kind] || [kind || t("Adjustment"), ""];
  }

  let users = [];
  let current = null;

  function statusBadge(status) {
    return status === "active"
      ? `<span class="badge ok"><span class="dot"></span>${esc(t("Active"))}</span>`
      : `<span class="badge err"><span class="dot"></span>${esc(t("Suspended"))}</span>`;
  }

  function query() {
    const p = new URLSearchParams();
    const q = $("q").value.trim();
    if (q) p.set("q", q);
    p.set("status", $("q-status").value);
    return p.toString();
  }

  function render() {
    $("rows").innerHTML = users.length
      ? users
          .map(
            (u) => `<tr data-id="${u.id}" style="cursor:pointer">
              <td>
                <strong>${esc(u.name || u.username)}</strong>
                <div class="sub">@${esc(u.username)} · ${esc(u.email)}</div>
              </td>
              <td>${statusBadge(u.status)}</td>
              <td class="num nowrap">${esc(fmtUsd(u.balance_usd))}</td>
              <td class="num">${fmtInt(u.keys)}</td>
              <td class="num">${fmtInt(u.requests)}</td>
              <td class="num nowrap">${esc(fmtUsd(u.spend_usd))}</td>
              <td>
                ${u.referred_by ? `<div class="sub">${esc(t("referred by @{user}", { user: u.referred_by }))}</div>` : ""}
                <span class="mono sub">${esc(u.referral_code || "—")}</span>
                <div class="sub">${esc(tn("{n} referral", "{n} referrals", u.referrals, { n: fmtInt(u.referrals) }))}</div>
              </td>
              <td class="sub nowrap" title="${esc(fmtDate(u.created_at))}">
                ${esc(fmtDate(u.created_at))}
                <div class="sub">${u.last_login_at ? esc(t("seen {when}", { when: fmtAgo(u.last_login_at) })) : esc(t("never signed in"))}</div>
              </td>
              <td><div class="actions"><button class="btn sm" data-act="manage" type="button">${esc(t("Manage"))}</button></div></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="9" class="empty">${esc(t("No users match."))}</td></tr>`;
    $("count-label").textContent = t("Showing {n} users", { n: fmtInt(users.length) });
  }

  function renderStats(totals) {
    $("u-total").textContent = fmtInt(totals.users);
    $("u-total-h").textContent = t("{n} new in the last 30 days", { n: fmtInt(totals.new_30d) });
    $("u-active").textContent = fmtInt(totals.active);
    $("u-active-h").textContent = totals.users
      ? t("{pct}% of all accounts", { pct: Math.round((totals.active / totals.users) * 100) })
      : t("Can sign in and call models");
    $("u-suspended").textContent = fmtInt(totals.suspended);
    $("u-balance").textContent = fmtUsd(totals.balance_usd);
  }

  async function load() {
    try {
      const data = await api("/users?" + query());
      users = data.users;
      renderStats(data.totals);
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderDetail() {
    const d = current;
    const u = d.user;
    $("um-title").textContent = "@" + u.username;
    $("um-name").textContent = u.name || u.username;
    $("um-handle").textContent = `@${u.username} · ${u.email}`;
    const av = $("um-avatar");
    if (av) {
      const source = (u.name || u.username || "?").trim();
      const parts = source.split(/\s+/).filter(Boolean);
      const initials = (parts.length > 1 ? parts[0][0] + parts[1][0] : source.slice(0, 1) || "?").toUpperCase();
      av.innerHTML =
        u.avatar && /^data:image\/(png|jpeg|webp|gif);base64,/.test(u.avatar)
          ? `<img src="${esc(u.avatar)}" alt="">`
          : esc(initials);
    }
    const bio = $("um-bio");
    if (bio) {
      bio.textContent = u.bio || "";
      bio.hidden = !u.bio;
    }
    const meta = [t("Joined {date}", { date: fmtDate(u.created_at) })];
    if (u.last_login_at) meta.push(t("Last login {date}", { date: fmtDate(u.last_login_at) }));
    if (u.referral_code) meta.push(t("Code {code}", { code: u.referral_code }));
    if (u.referred_by) meta.push(t("Referred by @{user}", { user: u.referred_by }));
    meta.push(tn("{n} referral", "{n} referrals", u.referrals, { n: u.referrals }));
    $("um-meta").textContent = meta.join(" · ");
    $("um-balance").textContent = fmtUsd(u.balance_usd);
    $("um-status").innerHTML = statusBadge(u.status);

    const toggle = $("um-toggle-status");
    if (u.status === "active") {
      toggle.textContent = t("Suspend account");
      toggle.className = "btn danger";
    } else {
      toggle.textContent = t("Reactivate account");
      toggle.className = "btn primary";
    }

    $("um-keys").innerHTML = d.keys.length
      ? d.keys
          .map(
            (k) => `<tr>
              <td><strong>${esc(k.name)}</strong></td>
              <td><span class="mono sub">${esc(k.key_display)}</span></td>
              <td>${
                k.enabled
                  ? `<span class="badge ok"><span class="dot"></span>${esc(t("Enabled"))}</span>`
                  : `<span class="badge"><span class="dot"></span>${esc(t("Disabled"))}</span>`
              }${k.expired ? ` <span class="badge err">${esc(t("Expired"))}</span>` : ""}</td>
              <td class="num nowrap">${esc(fmtUsd(k.used_usd))} / ${k.quota_usd > 0 ? esc(fmtUsd(k.quota_usd)) : "∞"}</td>
              <td class="num">${fmtInt(k.request_count)}</td>
              <td class="sub nowrap" title="${esc(fmtDate(k.last_used_at))}">${k.last_used_at ? esc(fmtAgo(k.last_used_at)) : esc(t("never"))}</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty">${esc(t("No API keys yet."))}</td></tr>`;

    $("um-txns").innerHTML = d.transactions.length
      ? d.transactions
          .map((txn) => {
            const [label, cls] = kindEntry(txn.kind);
            const amount = Math.abs(txn.amount_usd);
            return `<tr>
              <td class="sub nowrap" title="${esc(fmtDate(txn.ts))}">${esc(fmtAgo(txn.ts))}</td>
              <td><span class="badge ${cls}">${esc(label)}</span></td>
              <td>${esc(txn.description || "—")}</td>
              <td class="num nowrap ${txn.amount_usd > 0 ? "amt-pos" : txn.amount_usd < 0 ? "amt-neg" : ""}">${txn.amount_usd > 0 ? "+" : txn.amount_usd < 0 ? "−" : ""}${esc(fmtUsd(amount))}</td>
              <td class="num nowrap">${esc(fmtUsd(txn.balance_after))}</td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="5" class="empty">${esc(t("No wallet transactions yet."))}</td></tr>`;

    $("um-reqs").innerHTML = d.requests.length
      ? d.requests
          .map(
            (r) => `<tr>
              <td class="sub nowrap" title="${esc(fmtDate(r.ts))}">${esc(fmtAgo(r.ts))}</td>
              <td class="mono">${esc(r.model || "—")}${r.stream ? ` <span class="badge">${esc(t("stream"))}</span>` : ""}</td>
              <td><span class="badge ${r.success ? "ok" : "err"}">${r.status_code || "ERR"}</span></td>
              <td class="num nowrap">${fmtInt(r.total_tokens)}</td>
              <td class="num nowrap">${esc(fmtUsd(r.cost_usd))}</td>
              <td class="num nowrap">${fmtInt(r.latency_ms)} ms</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty">${esc(t("No requests yet."))}</td></tr>`;
  }

  async function openUser(id) {
    try {
      current = await api("/users/" + id);
      $("um-wallet-form").reset();
      $("um-password-form").reset();
      renderDetail();
      openModal("user-modal");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function reloadDetail() {
    if (!current) return;
    current = await api("/users/" + current.user.id);
    renderDetail();
  }

  $("rows").addEventListener("click", (event) => {
    const tr = event.target.closest("tr[data-id]");
    if (!tr) return;
    openUser(parseInt(tr.dataset.id, 10));
  });

  $("um-wallet-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!current) return;
    const btn = $("um-wallet-save");
    btn.disabled = true;
    try {
      const amount = parseFloat($("um-amount").value);
      if (!amount) {
        toast(t("Enter a non-zero amount"), "err");
        return;
      }
      await api(`/users/${current.user.id}/wallet`, {
        method: "POST",
        body: { amount_usd: amount, description: $("um-note").value.trim() },
      });
      $("um-wallet-form").reset();
      toast(amount > 0 ? t("Credit applied") : t("Debit applied"), "ok");
      await Promise.all([reloadDetail(), load()]);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("um-toggle-status").addEventListener("click", async () => {
    if (!current) return;
    const target = current.user.status === "active" ? "suspended" : "active";
    try {
      await api(`/users/${current.user.id}/status`, { method: "POST", body: { status: target } });
      toast(target === "active" ? t("Account reactivated") : t("Account suspended"), "ok");
      await Promise.all([reloadDetail(), load()]);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("um-password-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!current) return;
    const value = $("um-new-password").value;
    if (value.length < 8) {
      toast(t("Password must be at least 8 characters"), "err");
      return;
    }
    try {
      await api(`/users/${current.user.id}/password`, { method: "POST", body: { new: value } });
      $("um-password-form").reset();
      toast(t("Password updated"), "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("um-delete").addEventListener("click", async () => {
    if (!current) return;
    const u = current.user;
    if (!confirm(t("Delete user @{user}? Their API keys, wallet history and voucher redemptions are removed. This cannot be undone.", { user: u.username }))) return;
    try {
      await api("/users/" + u.id, { method: "DELETE" });
      closeModal("user-modal");
      current = null;
      toast(t("User deleted"), "ok");
      await load();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  const reload = debounce(() => load(), 250);
  $("q").addEventListener("input", reload);
  $("q-status").addEventListener("change", () => load());
  $("refresh").addEventListener("click", () => load());

  load();
})();
