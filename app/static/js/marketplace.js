(function () {
  "use strict";
  const { t } = window.GW;
  const $ = (id) => document.getElementById(id);
  const grid = $("mk-grid");
  if (!grid) return;
  const cards = Array.from(grid.querySelectorAll(".mk-card"));
  const q = $("mk-q");
  const provider = $("mk-provider");
  const sort = $("mk-sort");
  const free = $("mk-free");
  const count = $("mk-count");
  const empty = $("mk-empty");
  const clear = $("mk-clear");
  const clear2 = $("mk-clear-2");
  const total = cards.length;

  function apply() {
    const needle = (q.value || "").trim().toLowerCase();
    const wantProvider = provider.value;
    const onlyFree = free.checked;
    const mode = sort.value;

    const ordered = cards.slice().sort((a, b) => {
      if (mode === "price-asc") return Number(a.dataset.price) - Number(b.dataset.price) || a.dataset.name.localeCompare(b.dataset.name);
      if (mode === "price-desc") return Number(b.dataset.price) - Number(a.dataset.price) || a.dataset.name.localeCompare(b.dataset.name);
      return a.dataset.name.localeCompare(b.dataset.name);
    });

    let shown = 0;
    ordered.forEach((card) => {
      const matches =
        (!needle || card.dataset.name.includes(needle)) &&
        (!wantProvider || card.dataset.providers.split("|").includes(wantProvider)) &&
        (!onlyFree || card.dataset.free === "1");
      card.hidden = !matches;
      if (matches) shown += 1;
      grid.appendChild(card);
    });
    count.textContent = t("Showing {shown} of {total} models", { shown: shown, total: total });
    if (empty) empty.classList.toggle("show", shown === 0);
  }

  function reset() {
    q.value = "";
    provider.value = "";
    sort.value = "name";
    free.checked = false;
    apply();
  }

  q.addEventListener("input", apply);
  provider.addEventListener("change", apply);
  sort.addEventListener("change", apply);
  free.addEventListener("change", apply);
  if (clear) clear.addEventListener("click", reset);
  if (clear2) clear2.addEventListener("click", reset);
  apply();
})();
