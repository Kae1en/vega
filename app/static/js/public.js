(function () {
  "use strict";
  const { copyText } = window.GW;

  // Snippet tabs: each .pub-tabs group controls the .pub-snippet panes next to it.
  document.querySelectorAll(".pub-tabs").forEach((tabs) => {
    const scope = tabs.closest(".pub-snippet-group") || tabs.parentElement;
    const buttons = Array.from(tabs.querySelectorAll(".pub-tab"));
    const panes = Array.from(scope.querySelectorAll(".pub-snippet"));
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        buttons.forEach((b) => b.classList.toggle("active", b === btn));
        panes.forEach((pane) => { pane.hidden = pane.dataset.pane !== btn.dataset.tab; });
      });
    });
    const copyBtn = tabs.querySelector("[data-copy-snippet]");
    if (copyBtn) {
      copyBtn.addEventListener("click", () => {
        const visible = panes.find((pane) => !pane.hidden);
        if (visible) copyText(visible.textContent);
      });
    }
  });

  // Mobile navigation drawer
  const menuBtn = document.getElementById("pub-menu-toggle");
  const drawer = document.getElementById("pub-drawer");
  const scrim = document.getElementById("pub-scrim");
  if (menuBtn && drawer) {
    const setOpen = (open, restoreFocus) => {
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
      const label = open ? menuBtn.dataset.labelClose : menuBtn.dataset.labelOpen;
      if (label) menuBtn.setAttribute("aria-label", label);
      drawer.hidden = !open;
      if (scrim) scrim.hidden = !open;
      document.body.classList.toggle("pub-menu-open", open);
      if (open) {
        const first = drawer.querySelector("a, button");
        if (first) first.focus({ preventScroll: true });
      } else if (restoreFocus) {
        menuBtn.focus({ preventScroll: true });
      }
    };
    menuBtn.addEventListener("click", () => setOpen(drawer.hidden, true));
    if (scrim) scrim.addEventListener("click", () => setOpen(false, true));
    drawer.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => setOpen(false, false));
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !drawer.hidden) setOpen(false, true);
    });
    window.addEventListener("resize", () => {
      if (!drawer.hidden && window.innerWidth > 920) setOpen(false, false);
    });
  }
})();
