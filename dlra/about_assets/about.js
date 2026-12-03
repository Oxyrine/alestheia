// The docket: one invoice on the desk at a time, and its refusal appears when you try the step.
// Without this script every invoice and refusal is on the page already.
(function () {
  const docket = document.querySelector(".docket");
  if (!docket) return;
  const stubs = [...docket.querySelectorAll(".stub")];
  const sheets = [...docket.querySelectorAll(".sheet")];
  const score = docket.querySelector(".score");
  const tried = new Set();

  function pick(id) {
    stubs.forEach((stub) => stub.setAttribute("aria-pressed", String(stub.dataset.case === id)));
    sheets.forEach((sheet) => sheet.classList.toggle("current", sheet.id === "case-" + id));
  }

  function count() {
    score.textContent = tried.size === stubs.length
      ? "Six tries and six refusals. Each reason locked a different step."
      : `You have tried ${tried.size} of ${stubs.length}.`;
  }

  docket.classList.add("live");
  docket.querySelector(".stubs").hidden = false;
  score.hidden = false;
  count();
  pick(stubs[0].dataset.case);

  docket.addEventListener("click", (event) => {
    const stub = event.target.closest(".stub");
    if (stub) pick(stub.dataset.case);
    const attempt = event.target.closest(".try");
    if (!attempt) return;
    const sheet = attempt.closest(".sheet");
    const id = sheet.id.slice("case-".length);
    sheet.classList.remove("tried");
    void sheet.offsetWidth; // restarts the barrier on a second press
    sheet.classList.add("tried");
    tried.add(id);
    stubs.find((s) => s.dataset.case === id).classList.add("refused");
    count();
  });
})();

// The name is written when it scrolls into view, not before anyone can see it.
(() => {
  const pens = [...document.querySelectorAll(".pen")].filter((el) => el.getBoundingClientRect().top > innerHeight);
  if (!pens.length || !("IntersectionObserver" in window)) return;
  pens.forEach((el) => el.classList.add("wait"));
  const seen = new IntersectionObserver((hits) => hits.forEach((h) => {
    if (h.isIntersecting) { h.target.classList.remove("wait"); seen.unobserve(h.target); }
  }), { threshold: 0.6 });
  pens.forEach((el) => seen.observe(el));
})();
