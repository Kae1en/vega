(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, openModal, closeModal } = window.GW;
  const $ = (id) => document.getElementById(id);

  let pools = [];
  let models = [];
  let modelMap = new Map();
  let editingId = null;

  function num(n) {
    n = Number(n) || 0;
    return n === 0 ? "0" : String(+n.toFixed(6));
  }

  function priceText(m) {
    if (m.free) return t("Free");
    return t("{input} / {output} per 1M", { input: "$" + num(m.input_per_mtok), output: "$" + num(m.output_per_mtok) });
  }

  function memberMeta(m) {
    if (!m.model) return t("Pick a model, or type one served by a wildcard channel.");
    const info = modelMap.get(m.model);
    if (!info) return t("Not in the current model list — callable only if a channel pattern matches it.");
    if (!info.available) return t("No enabled route yet — add a channel or custom endpoint.");
    const bits = [info.routes.join(", "), priceText(info)];
    if (info.context_length) bits.push(t("{n} ctx", { n: fmtInt(info.context_length) }));
    if (info.max_output_tokens) bits.push(t("max {n} out", { n: fmtInt(info.max_output_tokens) }));
    return bits.join(" · ");
  }

  function metaClass(model) {
    if (!model) return "sub";
    const info = modelMap.get(model);
    if (!info || !info.available) return "sub warn-text";
    return "sub";
  }

  function render() {
    $("pool-rows").innerHTML = pools.length
      ? pools
          .map((p) => {
            const chips = p.members
              .map(
                (m, i) =>
                  `<span class="pool-chip${m.available ? "" : " off"}" title="${esc(
                    m.available ? m.routes.join(", ") : t("No enabled route")
                  )}"><span class="pool-chip-idx">${i + 1}</span><code>${esc(m.model)}</code>${
                    m.free ? `<span class="pool-chip-tag">${esc(t("free"))}</span>` : ""
                  }${m.available ? "" : `<span class="pool-chip-tag err">${esc(t("offline"))}</span>`}</span>`
              )
              .join("");
            const strat =
              p.strategy === "random"
                ? `<span class="badge accent">${esc(t("Load balance"))}</span><div class="sub">${esc(t("weighted random, then failover"))}</div>`
                : `<span class="badge accent">${esc(t("Failover"))}</span><div class="sub">${
                    p.members.length === 1 ? esc(t("single model route")) : esc(t("tries models in order"))
                  }</div>`;
            const priceBadge = p.free
              ? `<span class="badge ok">${esc(t("Free pool"))}</span>`
              : p.effective_free
              ? `<span class="badge ok" title="${esc(t("All member models are free"))}">${esc(t("Free"))}</span>`
              : `<span class="badge">${esc(t("Member prices"))}</span>`;
            const status = p.enabled
              ? `<span class="badge ok"><span class="dot"></span>${esc(t("Enabled"))}</span>`
              : `<span class="badge err"><span class="dot"></span>${esc(t("Disabled"))}</span>`;
            const avail =
              p.available_count === p.members.length
                ? ""
                : `<div class="sub warn-text">${esc(t("{available}/{total} routable", { available: p.available_count, total: p.members.length }))}</div>`;
            return `<tr data-id="${p.id}">
              <td><code class="mono"><strong>${esc(p.name)}</strong></code>${p.description ? `<div class="sub">${esc(p.description)}</div>` : ""}</td>
              <td><div class="chips">${chips || `<span class="sub">${esc(t("none"))}</span>`}</div>${avail}</td>
              <td>${strat}</td>
              <td>${priceBadge}</td>
              <td>${status}</td>
              <td><div class="actions">
                <button class="btn sm" data-act="edit" type="button">${esc(t("Edit"))}</button>
                <button class="btn sm" data-act="toggle" type="button">${esc(p.enabled ? t("Disable") : t("Enable"))}</button>
                <button class="btn sm danger" data-act="delete" type="button">${esc(t("Delete"))}</button>
              </div></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="empty">${esc(t("No routing pools yet. Click"))} <strong>${esc(t("New pool"))}</strong> ${esc(t("to group models under one name — or make a free pool."))}</td></tr>`;
  }

  async function load() {
    try {
      const res = await api("/pools");
      pools = res.pools;
      models = res.models;
      modelMap = new Map(models.map((m) => [m.model, m]));
      $("pool-model-list").innerHTML = models.map((m) => `<option value="${esc(m.model)}"></option>`).join("");
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---- member editor (DOM-backed so typing never loses focus)

  function currentMembers() {
    return Array.from($("pool-members").querySelectorAll(".pool-member")).map((row) => ({
      model: row.querySelector(".pool-model").value.trim(),
      weight: parseInt(row.querySelector(".pool-weight").value, 10) || 1,
    }));
  }

  function refreshRowMeta(row) {
    const model = row.querySelector(".pool-model").value.trim();
    const meta = row.querySelector(".pool-member-meta");
    meta.textContent = memberMeta({ model });
    meta.className = "pool-member-meta " + metaClass(model);
  }

  function renderMembers(list) {
    const box = $("pool-members");
    if (!list.length) {
      box.innerHTML = `<div class="pool-empty sub">${esc(t("No models yet — click"))} <strong>${esc(t("Add model"))}</strong> ${esc(t("or"))} <strong>${esc(t("Add free models"))}</strong>.</div>`;
      return;
    }
    box.innerHTML = list
      .map((m, i) => {
        const model = m.model || "";
        const metaText = memberMeta({ model });
        const metaCls = metaClass(model);
        return `<div class="pool-member" data-idx="${i}">
          <span class="pool-ord">${i + 1}</span>
          <div class="pool-member-main">
            <input class="input mono pool-model" list="pool-model-list" value="${esc(model)}" placeholder="${esc(t("model name"))}" autocomplete="off" aria-label="${esc(t("Model {n}", { n: i + 1 }))}">
            <div class="pool-member-meta ${metaCls}">${esc(metaText)}</div>
          </div>
          <label class="pool-weight-wrap">
            <span class="sub">${esc(t("Weight"))}</span>
            <input class="input pool-weight" type="number" min="1" max="1000" step="1" value="${esc(m.weight || 1)}" aria-label="${esc(t("Weight"))}">
          </label>
          <div class="pool-member-actions">
            <button class="btn sm" type="button" data-move="up" title="${esc(t("Move up"))}" aria-label="${esc(t("Move up"))}"${i === 0 ? " disabled" : ""}>&uarr;</button>
            <button class="btn sm" type="button" data-move="down" title="${esc(t("Move down"))}" aria-label="${esc(t("Move down"))}"${i === list.length - 1 ? " disabled" : ""}>&darr;</button>
            <button class="btn sm danger" type="button" data-remove title="${esc(t("Remove"))}" aria-label="${esc(t("Remove"))}">&times;</button>
          </div>
        </div>`;
      })
      .join("");
  }

  function syncStrategy() {
    const strat = $("f-strategy").value;
    $("pool-members").dataset.strategy = strat;
    $("f-strategy-help").textContent =
      strat === "random"
        ? t("Picks a model by weight on each request; if it fails, tries the remaining models in the same order.")
        : t("Tries the first model\'s channels, then moves down the list until one answers.");
  }

  function openForm(pool) {
    editingId = pool ? pool.id : null;
    $("pool-modal-title").textContent = pool ? t("Edit pool") : t("New pool");
    $("f-name").value = pool ? pool.name : "";
    $("f-strategy").value = pool ? pool.strategy : "failover";
    $("f-desc").value = pool ? pool.description : "";
    $("f-free").checked = pool ? !!pool.free : false;
    $("f-enabled").checked = pool ? !!pool.enabled : true;
    renderMembers(
      pool ? pool.members.map((m) => ({ model: m.model, weight: m.weight || 1 })) : [{ model: "", weight: 1 }]
    );
    syncStrategy();
    openModal("pool-modal");
  }

  $("add").addEventListener("click", () => openForm(null));
  $("f-strategy").addEventListener("change", syncStrategy);

  $("add-member").addEventListener("click", () => {
    const list = currentMembers();
    list.push({ model: "", weight: 1 });
    renderMembers(list);
    const inputs = $("pool-members").querySelectorAll(".pool-model");
    if (inputs.length) inputs[inputs.length - 1].focus();
  });

  $("add-free").addEventListener("click", () => {
    const list = currentMembers().filter((m) => m.model);
    const have = new Set(list.map((m) => m.model));
    const freeModels = models.filter((m) => m.free && !have.has(m.model));
    if (!freeModels.length) {
      toast(t("No additional free models are available"), "");
      return;
    }
    freeModels.forEach((m) => list.push({ model: m.model, weight: 1 }));
    renderMembers(list);
    toast(tn("Added {n} free model", "Added {n} free models", freeModels.length, { n: freeModels.length }), "ok");
  });

  $("pool-members").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-move], button[data-remove]");
    if (!btn) return;
    const row = btn.closest(".pool-member");
    const list = currentMembers();
    const idx = parseInt(row.dataset.idx, 10);
    if (btn.dataset.remove !== undefined) list.splice(idx, 1);
    else if (btn.dataset.move === "up" && idx > 0) [list[idx - 1], list[idx]] = [list[idx], list[idx - 1]];
    else if (btn.dataset.move === "down" && idx < list.length - 1) [list[idx + 1], list[idx]] = [list[idx], list[idx + 1]];
    else return;
    renderMembers(list);
  });

  $("pool-members").addEventListener("input", (event) => {
    const row = event.target.closest(".pool-member");
    if (row && event.target.classList.contains("pool-model")) refreshRowMeta(row);
  });

  $("pool-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const members = currentMembers()
      .filter((m) => m.model)
      .map((m) => ({ model: m.model, weight: m.weight }));
    if (!members.length) {
      toast(t("Add at least one model to the pool"), "err");
      return;
    }
    const body = {
      name: $("f-name").value.trim(),
      description: $("f-desc").value.trim(),
      strategy: $("f-strategy").value,
      free: $("f-free").checked,
      enabled: $("f-enabled").checked,
      members,
    };
    const btn = $("save");
    btn.disabled = true;
    try {
      if (editingId === null) await api("/pools", { method: "POST", body });
      else await api("/pools/" + editingId, { method: "PUT", body });
      closeModal("pool-modal");
      toast(t("Routing pool saved"), "ok");
      await load();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("pool-rows").addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const id = parseInt(btn.closest("tr").dataset.id, 10);
    const pool = pools.find((p) => p.id === id);
    if (!pool) return;
    if (btn.dataset.act === "edit") {
      openForm(pool);
    } else if (btn.dataset.act === "toggle") {
      try {
        await api("/pools/" + id + "/toggle", { method: "POST" });
        toast(pool.enabled ? t("Pool disabled") : t("Pool enabled"), "ok");
        await load();
      } catch (err) {
        toast(err.message, "err");
      }
    } else if (btn.dataset.act === "delete") {
      if (!confirm(t('Delete routing pool "{name}"? Calls to this name will stop working. Member models and channels stay unchanged.', { name: pool.name }))) return;
      try {
        await api("/pools/" + id, { method: "DELETE" });
        toast(t("Routing pool deleted"), "ok");
        await load();
      } catch (err) {
        toast(err.message, "err");
      }
    }
  });

  load();
})();
