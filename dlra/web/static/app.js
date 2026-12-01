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
  // Every step says the same thing twice: in plain words, or in the terms the product uses.
  const CASE = "/cases/K-1089"; // the invoice the visitor plays the buyer for
  const STEPS = [
    { page: "/", target: "board", who: "ledger", mood: "read",
      simple: "Each box is a bill that hasn't been paid. I'm Ledger. I read the emails and papers to work out why.",
      regular: "Each slip is an overdue invoice. I'm Ledger. I read the ledger, documents, emails and bank lines, and propose a diagnosis." },
    { page: "/", target: "board", who: "gate", mood: "wait",
      simple: "I'm Gate. I check a fixed list of rules. If a step isn't allowed, it doesn't happen.",
      regular: "I'm Gate, the policy engine, written in plain code. Each action is checked against the rule table before it is queued, and again before it is sent." },
    { page: "/cases/K-1052", target: "rail", who: "ledger", mood: "read",
      simple: "Follow the line from left to right. News arrives, I read it, I decide why the bill is unpaid, Gate checks, and then it is done or it is your turn.",
      regular: "The rail shows the pipeline for this invoice: inbox, reading, diagnosis, rule gate, then either done or a card for the supplier." },
    { page: "/cases/K-1052", target: "diagnosis", who: "ledger", mood: "propose",
      simple: "This customer says some boxes arrived damaged. So I think the bill is unpaid because they disagree with it.",
      regular: "The buyer reports damaged cartons, so I propose Dispute. Code computes the confidence score and cites the evidence behind it." },
    { page: "/cases/K-1052", target: "gate-says", who: "gate", mood: "refuse",
      simple: "A 'please pay' reminder was about to go out. You don't chase someone who is complaining, so I stopped it.",
      regular: "An age-based payment reminder was queued. Rule H-04 bars reminders on a disputed invoice, so I refused it and recorded the rule." },
    { page: "/ops", target: "cards", who: "gate", mood: "wait",
      simple: "When I stop something, or nobody can be sure, you get a note like these. You make the final call.",
      regular: "Refusals and thin evidence raise a card naming the rule and the evidence. Your decision is logged as an event and the case is re-run." },
    { id: "play", page: CASE, target: "buyer", who: "ledger", mood: "propose",
      simple: "Now pretend to be the customer. Press Play the buyer.",
      regular: "Now act as the buyer. Play the buyer opens this invoice's private buyer link.",
      next: "Play the buyer" },
    { id: "form", page: "buyer", target: "buyer-actions", who: "ledger", mood: "wait",
      simple: "This is what your customer sees. Open Raise a dispute, pick a reason, say what is wrong, and send it.",
      regular: "The buyer page: no login, one invoice, and none of the supplier's limits. Submit a dispute, or report a payment with a made-up UTR.",
      next: "Skip this part" },
    { id: "sent", page: "buyer", target: "buyer-back", who: "gate", mood: "allow",
      simple: "Your message arrived. Press the button at the top to go back and see what happened.",
      regular: "The submission is stored as an event and the case has been re-run. Go back to the supplier's view.",
      next: "Go back" },
    { id: "end", page: CASE, target: "rail", who: "gate", mood: "allow",
      simple: "Every new message gets read and checked again. Press Replay to watch the steps. Reset lets you start over.",
      regular: "Each new input re-runs the diagnosis and the rule checks. Replay this run to watch it, or reset the demo data.",
      next: "Finish" },
  ];
  const at = (id) => STEPS.findIndex((step) => step.id === id);
  const onPage = (step) => (step.page === "buyer" ? location.pathname.startsWith("/b/") : location.pathname === step.page);
  const panel = document.getElementById("tour");
  const KEY = "dlra-tour";
  let state = store.get(KEY); // { step, active, level: "simple" | "regular" | null }
  if (state && !STEPS[state.step]) state = null;

  function save(change) {
    state = { step: 0, active: true, level: null, ...state, ...change };
    store.set(KEY, state);
  }

  function face(who, mood) {
    panel.querySelectorAll("[data-face]").forEach((el) => {
      el.hidden = el.dataset.face !== who;
      const mascot = el.querySelector(".mascot");
      mascot.className = mascot.className.replace(/mood-\w+/, `mood-${el.hidden ? "idle" : mood}`);
    });
    panel.querySelector(".tour-who").textContent = who === "gate" ? "Gate" : "Ledger";
  }

  function show() {
    if (!panel) return;
    document.querySelectorAll(".tour-target").forEach((el) => el.classList.remove("tour-target"));
    const active = Boolean(state && state.active);
    panel.hidden = !active;
    document.body.classList.toggle("touring", active);
    if (!active) return;
    const choosing = !state.level;
    panel.querySelector("[data-tour-choose]").hidden = !choosing;
    panel.querySelector("[data-tour-walk]").hidden = choosing;
    if (choosing) {
      face("ledger", "propose");
      panel.querySelector(".tour-text").textContent =
        "Hello! Gate and I can walk you through how this works. How should we explain it?";
      return;
    }
    const step = STEPS[state.step];
    face(step.who, step.mood);
    panel.querySelector(".tour-text").textContent = step[state.level];
    panel.querySelector(".tour-count").textContent = `Step ${state.step + 1} of ${STEPS.length}`;
    panel.querySelector("[data-tour-switch]").textContent =
      state.level === "simple" ? "Use business terms" : "Use plain words";
    panel.querySelector("[data-tour-back]").disabled = state.step === 0;
    panel.querySelector("[data-tour-next]").textContent = onPage(step) ? step.next || "Next" : "Show me";
    highlight(state.step > 0);
  }

  function highlight(scroll) {
    if (!panel || !state || !state.active || !state.level) return;
    const step = STEPS[state.step];
    const target = onPage(step) && document.querySelector(`[data-tour="${step.target}"]`);
    if (!target) return;
    target.classList.add("tour-target");
    if (scroll) target.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
  }

  function go(step) {
    // the buyer page has no address of its own: those steps are reached through Play the buyer
    if (STEPS[step].page === "buyer" && !location.pathname.startsWith("/b/")) step = at("play");
    save({ step, active: true });
    const page = STEPS[step].page;
    if (page !== "buyer" && location.pathname !== page) location.assign(page);
    else show();
  }

  function stop() {
    save({ active: false });
    show();
  }

  function advance() {
    const step = STEPS[state.step];
    if (!onPage(step)) go(state.step);
    else if (step.id === "play") {
      const form = document.querySelector("[data-play-buyer]");
      if (form) form.requestSubmit(); else go(at("end"));
    } else if (step.page === "buyer") go(at("end"));
    else if (step.id === "end") stop();
    else go(state.step + 1);
  }

  if (panel) {
    if (new URLSearchParams(location.search).get("tour") === "1") {
      state = null;
      save({});
      history.replaceState(null, "", location.pathname);
    }
    // keep up with what the visitor does on the buyer page
    if (state && state.active && location.pathname.startsWith("/b/")) {
      if (state.step === at("play")) save({ step: at("form") });
      if (state.step === at("form") && new URLSearchParams(location.search).has("done")) save({ step: at("sent") });
    }
    show();
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && state && state.active) stop();
    });
    // playing the buyer finishes that step
    document.addEventListener("submit", (event) => {
      if (event.target.matches("[data-play-buyer]") && state && state.active && state.step === at("play")) {
        save({ step: at("form") });
      }
    });
  }

  document.addEventListener("click", (event) => {
    if (panel) {
      if (event.target.closest("[data-tour-start]")) {
        save({ step: 0, active: true, level: null });
        show();
      }
      const level = event.target.closest("[data-tour-level]");
      if (level) {
        save({ level: level.dataset.tourLevel, active: true });
        go(state.step);
      }
      if (event.target.closest("[data-tour-switch]")) {
        save({ level: state.level === "simple" ? "regular" : "simple" });
        show();
      }
      if (event.target.closest("[data-tour-skip]")) stop();
      if (event.target.closest("[data-tour-back]")) {
        // from the last step, "back" returns to Play the buyer: the buyer page cannot be reopened by address
        go(STEPS[state.step].id === "end" ? at("play") : Math.max(0, state.step - 1));
      }
      if (event.target.closest("[data-tour-next]")) advance();
      if (event.target.closest("[data-buyer-back]") && state && state.active) save({ step: at("end") });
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
