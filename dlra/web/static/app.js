// Small behaviours only: live panel refresh, copy buttons, password toggle, confirm-in-place.
// A file (not inline) so the page keeps CSP default-src 'self'.
(function () {
  // Case view: refresh the panels every 3 s so a replay shows up without a reload.
  const live = document.querySelector("[data-refresh]");
  if (live) {
    const url = live.getAttribute("data-refresh");
    const stamp = document.querySelector("[data-updated]");
    setInterval(async () => {
      if (document.hidden) return;
      try {
        const response = await fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (!response.ok) return;
        const html = await response.text();
        if (html !== live.dataset.last) {
          live.innerHTML = html;
          live.dataset.last = html;
        }
        if (stamp) stamp.textContent = new Date().toLocaleTimeString();
      } catch (_) { /* offline: try again on the next tick */ }
    }, 3000);
  }

  document.addEventListener("click", (event) => {
    const copy = event.target.closest("[data-copy]");
    if (copy) {
      const value = copy.getAttribute("data-copy") || document.getElementById(copy.getAttribute("data-copy-from")).value;
      navigator.clipboard.writeText(value).then(() => {
        const label = copy.textContent;
        copy.textContent = "Copied";
        setTimeout(() => { copy.textContent = label; }, 1200);
      });
    }
    const toggle = event.target.closest("[data-toggle-password]");
    if (toggle) {
      const input = document.getElementById(toggle.getAttribute("data-toggle-password"));
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      toggle.textContent = show ? "Hide" : "Show";
      toggle.setAttribute("aria-pressed", String(show));
    }
    const ask = event.target.closest("[data-confirm-open]");
    if (ask) {
      document.getElementById(ask.getAttribute("data-confirm-open")).classList.add("open");
      ask.hidden = true;
    }
  });
})();
