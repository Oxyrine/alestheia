// Small behaviours only: live panel refresh, the rail, the guided tour, copy buttons, password toggle,
// confirm-in-place. A file (not inline) so the page keeps CSP default-src 'self'.
(function () {
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // storage can be missing or throw (private windows): everything works without it
  const store = {
    get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch (_) { return null; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* not kept */ } },
  };

  // --- the rail on a case page -------------------------------------------
  const box = document.querySelector(".rail-box");
  const rail = box && box.querySelector(".rail");
  let timers = [];

  function place(stop, gate, who) {
    rail.className = `rail at-${stop} gate-${gate} who-${who}`;
    rail.querySelector(".stop-4").textContent = who === "you" ? "Your card" : "Done";
  }

  function current() {
    const data = document.querySelector("[data-stage]");
    return data ? data.dataset : null;
  }

  // walk the slip from the inbox to where the last run left it, so the order of work is visible
  function replay() {
    const end = current();
    if (!rail || !end) return;
    timers.forEach(clearTimeout);
    if (calm) { place(end.stop, end.gate, end.who); return; }
    place(0, "idle", "agent");
    timers = [];
    for (let stop = 1; stop <= Number(end.stop); stop++) {
      timers.push(setTimeout(() => place(stop, stop >= 3 ? end.gate : "idle", stop === 4 ? end.who : "agent"), stop * 650));
    }
  }

  // play it once when this tab sees a new run for the case (for example, after playing the buyer)
  if (rail && current()) {
    const key = `dlra-run-${box.dataset.case}`;
    const run = current().run;
    let seen = null;
    try { seen = sessionStorage.getItem(key); sessionStorage.setItem(key, run); } catch (_) { /* not kept */ }
    if (seen && seen !== run) replay();
  }

  // Case view: refresh the panels every 3 s so a new run shows up without a reload.
  const live = document.querySelector("[data-refresh]");
  if (live) {
    const url = live.getAttribute("data-refresh");
    const stamp = document.querySelector("[data-updated]");
    let last; // the previous response; undefined until the first tick
    setInterval(async () => {
      if (document.hidden) return;
      try {
        const response = await fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (!response.ok || response.redirected) return;
        const html = await response.text();
        if (html !== last) {
          const before = current() && current().run;
          const first = last === undefined;
          last = html;
          // our own server-rendered fragment; DOMParser never runs scripts
          const fragment = new DOMParser().parseFromString(html, "text/html");
          live.replaceChildren(...fragment.body.childNodes);
          highlight(false); // the tour's target may have just been replaced
          if (!first && current() && current().run !== before) {
            live.classList.remove("just-changed");
            void live.offsetWidth; // restart the animation
            live.classList.add("just-changed");
            replay();
          }
        }
        if (stamp) stamp.textContent = new Date().toLocaleTimeString();
      } catch (_) { /* offline: try again on the next tick */ }
    }, 3000);
  }

  // --- a decided card slides off the stack ---------------------------------
  document.addEventListener("submit", (event) => {
    const form = event.target;
    const card = form.closest(".card");
    if (!card || calm || form.dataset.leaving || !form.requestSubmit) return;
    event.preventDefault();
    form.dataset.leaving = "1";
    card.classList.add("leaving");
    const submitter = event.submitter;
    setTimeout(() => form.requestSubmit(submitter), 240);
  });

  // --- guided tour (public demo only) --------------------------------------
  const STEPS = [
    { page: "/", target: "board", who: "ledger", mood: "read",
      text: "Each slip is an unpaid invoice. I'm Ledger. I read the emails, documents and bank lines, then propose why it's unpaid." },
    { page: "/", target: "board", who: "gate", mood: "wait",
      text: "I'm Gate, plain code. Nothing goes out unless the rules for that reason allow it." },
    { page: "/cases/K-1052", target: "rail", who: "ledger", mood: "propose",
      text: "This buyer says goods arrived damaged. The rail shows the path: inbox, reading, diagnosis, rule gate, outcome." },
    { page: "/cases/K-1052", target: "gate-says", who: "gate", mood: "refuse",
      text: "A payment reminder was already queued. A disputed invoice must not be chased, so I refused it and named the rule." },
    { page: "/ops", target: "cards", who: "gate", mood: "wait",
      text: "When I refuse something or the evidence is thin, a person gets a card with the rule and the evidence. You decide." },
    { page: "/cases/K-1089", target: "buyer", who: "ledger", mood: "propose",
      text: "Now be the buyer. Press Play the buyer, raise a dispute or report a payment, then come back with the button at the top." },
    { page: "/cases/K-1089", target: "rail", who: "gate", mood: "allow",
      text: "Every new message is read and checked again. Replay the run to watch it, and reset the demo whenever you like." },
  ];
  const panel = document.getElementById("tour");
  const KEY = "dlra-tour";
  let state = store.get(KEY);
  if (state && !STEPS[state.step]) state = null;

  function show() {
    if (!panel) return;
    document.querySelectorAll(".tour-target").forEach((el) => el.classList.remove("tour-target"));
    const active = Boolean(state && state.active);
    panel.hidden = !active;
    document.body.classList.toggle("touring", active);
    if (!active) return;
    const step = STEPS[state.step];
    const here = location.pathname === step.page;
    panel.querySelectorAll("[data-face]").forEach((face) => {
      face.hidden = face.dataset.face !== step.who;
      const mascot = face.querySelector(".mascot");
      mascot.className = mascot.className.replace(/mood-\w+/, `mood-${face.hidden ? "idle" : step.mood}`);
    });
    panel.querySelector(".tour-who").textContent = step.who === "gate" ? "Gate" : "Ledger";
    panel.querySelector(".tour-text").textContent = step.text;
    panel.querySelector(".tour-count").textContent = `Step ${state.step + 1} of ${STEPS.length}`;
    panel.querySelector("[data-tour-back]").disabled = state.step === 0;
    const next = panel.querySelector("[data-tour-next]");
    next.textContent = !here ? "Show me" : state.step === STEPS.length - 1 ? "Finish" : "Next";
    highlight(state.step > 0);
  }

  function highlight(scroll) {
    if (!panel || !state || !state.active) return;
    const step = STEPS[state.step];
    const target = location.pathname === step.page && document.querySelector(`[data-tour="${step.target}"]`);
    if (!target) return;
    target.classList.add("tour-target");
    if (scroll) target.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
  }

  function go(step, active = true) {
    state = { step, active };
    store.set(KEY, state);
    if (active && location.pathname !== STEPS[step].page) location.assign(STEPS[step].page);
    else show();
  }

  if (panel) {
    if (new URLSearchParams(location.search).get("tour") === "1") {
      state = { step: 0, active: true };
      store.set(KEY, state);
      history.replaceState(null, "", location.pathname);
    }
    show();
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && state && state.active) go(state.step, false);
    });
  }

  // playing the buyer finishes that step: on the way back the tour shows what changed
  document.addEventListener("submit", (event) => {
    if (event.target.matches("[data-play-buyer]") && state && state.active && state.step === 5) {
      store.set(KEY, { step: 6, active: true });
    }
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-tour-start]")) go(0);
    if (panel && state) {
      if (event.target.closest("[data-tour-skip]")) go(state.step, false);
      if (event.target.closest("[data-tour-back]")) go(Math.max(0, state.step - 1));
      if (event.target.closest("[data-tour-next]")) {
        if (location.pathname !== STEPS[state.step].page) location.assign(STEPS[state.step].page);
        else if (state.step === STEPS.length - 1) go(state.step, false);
        else go(state.step + 1);
      }
    }
    if (event.target.closest("[data-rail-replay]")) replay();

    const copy = event.target.closest("[data-copy], [data-copy-from]");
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
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      toggle.textContent = reveal ? "Hide" : "Show";
      toggle.setAttribute("aria-pressed", String(reveal));
    }
    const ask = event.target.closest("[data-confirm-open]");
    if (ask) {
      document.getElementById(ask.getAttribute("data-confirm-open")).classList.add("open");
      ask.hidden = true;
    }
  });
})();
