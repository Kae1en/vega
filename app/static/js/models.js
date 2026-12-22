(function () {
  "use strict";
  const { t, tn, api, esc, toast, fmtInt, openModal, closeModal } = window.GW;
  const $ = (id) => document.getElementById(id);

  let prices = [];
  let discovered = [];

  function num(n) {
    n = Number(n) || 0;
    return n === 0 ? "0" : String(+n.toFixed(6));
  }

  function typeBadge(p) {
    if (p.free) return `<span class="badge ok"><span class="dot"></span>${esc(t("Free"))}</span>`;
    if (Number(p.input_per_mtok) === 0 && Number(p.output_per_mtok) === 0) return `<span class="badge">${esc(t("Unpriced"))}</span>`;
    return `<span class="badge accent">${esc(t("Paid"))}</span>`;
  }

  function endpointCell(p) {
    if (!p.endpoint_url) return `<span class="sub">${esc(t("Channel default"))}</span>`;
    return `<span class="mono trunc" title="${esc(p.endpoint_url)}">${esc(p.endpoint_url)}</span>
      <div class="sub">${p.has_endpoint_key ? esc(t("custom key")) : esc(t("no key"))}</div>`;
  }

  function render() {
    const byModel = new Map(prices.map((p) => [p.model, p]));
    $("price-count").textContent = prices.length ? t("{n} configured", { n: prices.length }) : "";
    $("price-rows").innerHTML = prices.length
      ? prices
          .map(
            (p) => `<tr data-id="${p.id}">
              <td><span class="mono">${esc(p.model)}</span>${p.note ? `<div class="sub">${esc(p.note)}</div>` : ""}</td>
              <td class="nowrap">${
                p.free
                  ? `<span class="mono">$0 / $0</span><div class="sub">${esc(t("free"))}${
                      Number(p.input_per_mtok) || Number(p.output_per_mtok)
                        ? ` · ${esc(t("list {input} / {output}", { input: "$" + num(p.input_per_mtok), output: "$" + num(p.output_per_mtok) }))}`
                        : ""
                    }</div>`
                  : `<span class="mono">$${esc(num(p.input_per_mtok))} / $${esc(num(p.output_per_mtok))}</span><div class="sub">${esc(t("input / output"))}</div>`
              }</td>
              <td class="num">${p.context_length ? fmtInt(p.context_length) : "—"}</td>
              <td class="num">${p.max_output_tokens ? fmtInt(p.max_output_tokens) : "—"}</td>
              <td>${typeBadge(p)}</td>
              <td>${endpointCell(p)}</td>
              <td><div class="actions"><button class="btn sm" data-act="edit" type="button">${esc(t("Edit"))}</button><button class="btn sm danger" data-act="delete" type="button">${esc(t("Delete"))}</button></div></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="empty">${esc(t("No model settings yet. Configure a model to set prices, limits, free access or a direct endpoint."))}</td></tr>`;

    $("disc-count").textContent = discovered.length ? tn("{n} model", "{n} models", discovered.length, { n: discovered.length }) : "";
    $("disc-rows").innerHTML = discovered.length
      ? discovered
          .map((d) => {
            const p = byModel.get(d.model);
            return `<tr>
              <td><span class="mono">${esc(d.model)}</span></td>
              <td class="sub">${esc(d.channels.join(", "))}</td>
              <td>${
                p
                  ? typeBadge(p)
                  : `<span class="badge"><span class="dot"></span>${esc(t("Not configured"))}</span>`
              }</td>
              <td><div class="actions"><button class="btn sm" type="button" data-price="${esc(d.model)}">${esc(p ? t("Edit") : t("Configure"))}</button></div></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="4" class="empty">${esc(t("No explicit model names yet. Add models to a channel or configure a model with a custom endpoint."))}</td></tr>`;

    $("model-list").innerHTML = discovered
      .map((d) => `<option value="${esc(d.model)}"></option>`)
      .join("");
  }

  async function load() {
    try {
      const res = await api("/prices");
      prices = res.prices;
      discovered = res.discovered;
      render();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function updateFree() {
    const free = $("f-free").checked;
    $("f-in").disabled = free;
    $("f-out").disabled = free;
  }

  function openForm(model, price) {
    $("price-form").reset();
    $("price-modal-title").textContent = price ? t("Edit model settings") : t("Configure model");
    $("f-model").value = model || "";
    $("f-model").readOnly = !!price;
    $("f-in").value = price ? price.input_per_mtok : 0;
    $("f-out").value = price ? price.output_per_mtok : 0;
    $("f-free").checked = price ? !!price.free : false;
    $("f-context").value = price ? price.context_length : 0;
    $("f-maxout").value = price ? price.max_output_tokens : 0;
    $("f-endpoint").value = price ? price.endpoint_url : "";
    $("f-endpoint-key").value = "";
    $("f-endpoint-key").placeholder =
      price && price.has_endpoint_key
        ? `${price.endpoint_api_key_masked}  ${t("(leave blank to keep)")}`
        : t("sk-… (optional)");
    $("f-note").value = price ? price.note : "";
    updateFree();
    openModal("price-modal");
  }

  $("add").addEventListener("click", () => openForm("", null));
  $("f-free").addEventListener("change", updateFree);

  $("price-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const btn = $("save");
    btn.disabled = true;
    try {
      await api("/prices", {
        method: "PUT",
        body: {
          model: $("f-model").value.trim(),
          input_per_mtok: parseFloat($("f-in").value) || 0,
          output_per_mtok: parseFloat($("f-out").value) || 0,
          note: $("f-note").value.trim(),
          context_length: parseInt($("f-context").value, 10) || 0,
          max_output_tokens: parseInt($("f-maxout").value, 10) || 0,
          free: $("f-free").checked,
          endpoint_url: $("f-endpoint").value.trim(),
          endpoint_api_key: $("f-endpoint-key").value.trim(),
        },
      });
      closeModal("price-modal");
      toast(t("Model settings saved"), "ok");
      await load();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("price-rows").addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const id = parseInt(btn.closest("tr").dataset.id, 10);
    const price = prices.find((p) => p.id === id);
    if (!price) return;
    if (btn.dataset.act === "edit") {
      openForm(price.model, price);
    } else if (btn.dataset.act === "delete") {
      if (!confirm(t('Delete settings for "{model}"? Its price, limits, free flag and custom endpoint will be removed. Channel routing stays unchanged.', { model: price.model }))) return;
      try {
        await api("/prices/" + id, { method: "DELETE" });
        toast(t("Model settings removed"), "ok");
        await load();
      } catch (err) {
        toast(err.message, "err");
      }
    }
  });

  $("disc-rows").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-price]");
    if (!btn) return;
    const model = btn.dataset.price;
    openForm(model, prices.find((p) => p.model === model) || null);
  });

  load();
})();
