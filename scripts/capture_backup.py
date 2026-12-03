"""Screenshots of the judge-facing flow, for when the network or the site fails in the room.

    uv run --with playwright python -m scripts.capture_backup [https://alestheia.onrender.com]

Writes docs/backup/NN-name.png in presentation order. Re-run after any change to /about or /results.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from dlra.about import CASES

OUT = Path(__file__).resolve().parents[1] / "docs" / "backup"


def main(base: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()
    n = 0

    def shot(target, name: str) -> None:
        nonlocal n
        n += 1
        target.screenshot(path=str(OUT / f"{n:02d}-{name}.png"))
        print(OUT / f"{n:02d}-{name}.png")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
        page.goto(f"{base}/about", wait_until="networkidle", timeout=120_000)  # cold start can take a minute
        shot(page, "problem-and-principle")
        for case, *_ in CASES:
            page.click(f'.stub[data-case="{case}"]')
            sheet = page.locator(f"#case-{case}")
            sheet.locator(".try").click()
            page.locator(f"#case-{case} .verdict").wait_for(state="visible")
            shot(sheet, f"case-{case}")
        shot(page.locator("#two-parts"), "two-parts")
        page.goto(f"{base}/demo?next=/results", wait_until="networkidle", timeout=60_000)
        shot(page, "results-top")
        page.screenshot(path=str(OUT / f"{n + 1:02d}-results-full.png"), full_page=True)
        print(OUT / f"{n + 1:02d}-results-full.png")
        browser.close()


if __name__ == "__main__":
    main((sys.argv[1] if len(sys.argv) > 1 else "https://alestheia.onrender.com").rstrip("/"))
