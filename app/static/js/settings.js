(function () {
  "use strict";
  const { t, api, toast, copyText, syncLangPicks } = window.GW;
  const $ = (id) => document.getElementById(id);

  const baseUrl = location.origin + "/v1";
  $("base-url").textContent = baseUrl;
  $("copy-url").addEventListener("click", () => copyText(baseUrl));

  function fill(s) {
    $("s-name").value = s.site_name;
    if ($("s-ui-lang")) $("s-ui-lang").value = s.ui_language || "en";
    if ($("s-admin-lang")) $("s-admin-lang").value = s.admin_language || s.ui_language || "en";
    $("s-fail").value = s.auto_disable_after;
    $("s-ret").value = s.log_retention_days;
    $("s-usage").checked = !!s.inject_stream_usage;
    $("s-signups").checked = s.allow_signups !== false;
    $("s-bonus").value = s.signup_bonus_usd ?? 1;
    $("s-affiliate").checked = s.affiliate_enabled !== false;
    $("s-aff-rate").value = s.affiliate_rate_pct ?? 10;
    if (syncLangPicks) syncLangPicks();
  }

  async function load() {
    try {
      fill(await api("/settings"));
    } catch (err) {
      toast(err.message, "err");
    }
  }

  $("settings-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const btn = $("s-save");
    btn.disabled = true;
    try {
      const saved = await api("/settings", {
        method: "PUT",
        body: {
          site_name: $("s-name").value.trim(),
          ui_language: $("s-ui-lang") ? $("s-ui-lang").value : undefined,
          admin_language: $("s-admin-lang") ? $("s-admin-lang").value : undefined,
          auto_disable_after: parseInt($("s-fail").value, 10) || 0,
          log_retention_days: parseInt($("s-ret").value, 10) || 0,
          inject_stream_usage: $("s-usage").checked,
          allow_signups: $("s-signups").checked,
          signup_bonus_usd: parseFloat($("s-bonus").value) || 0,
          affiliate_enabled: $("s-affiliate").checked,
          affiliate_rate_pct: parseFloat($("s-aff-rate").value) || 0,
        },
      });
      fill(saved);
      if ($("s-admin-lang") && saved.admin_language && saved.admin_language !== window.GW_LANG) {
        location.reload();
        return;
      }
      toast(t("Settings saved"), "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("pw-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const btn = $("pw-save");
    btn.disabled = true;
    try {
      await api("/password", { method: "POST", body: { current: $("pw-cur").value, new: $("pw-new").value } });
      $("pw-cur").value = "";
      $("pw-new").value = "";
      toast(t("Password updated"), "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  load();
})();
