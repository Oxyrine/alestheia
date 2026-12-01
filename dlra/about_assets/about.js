// Replays the hero exchange. The page is complete without it.
(function () {
  const button = document.querySelector(".replay");
  const turns = document.querySelector(".turns");
  if (!button || !turns || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  button.hidden = false;
  button.addEventListener("click", () => {
    turns.getAnimations({ subtree: true }).forEach((animation) => {
      if (animation.animationName === "blink") return;
      animation.cancel();
      animation.play();
    });
  });
})();
