# Presenting the demo

Live site: https://alestheia.onrender.com (Render free plan: it sleeps after idle time and a cold start can take about a minute).

## Before going on

1. Five minutes ahead, open `/healthz` until it answers `{"ok":true,...,"mode":"llm"}` (mode must say `llm`), then open `/about`. Do this on the presentation device and network.
2. Open `/about` and press **Make it try** on one case to confirm the verdict panel appears.
3. Open `/demo?next=/results`. The version line must read `rules-frozen-v7`.
4. Keep the screenshots in `docs/backup/` open in a second window (see below).

## Order on stage

Problem, principle, six cases, in-two-parts example, results. This is the order of `/about`, top to bottom.

| Step | URL |
| --- | --- |
| Problem, principle, six cases, in-two-parts example | `/about` |
| One case in the dashboard | `/demo?next=/cases/K-1060` (also K-1077, the contact conflict) |
| Results page | `/demo?next=/results` |

The central demo needs no live model call and no outside lookup. The model's answers are replayed from the committed cache
(`LLM_OFFLINE=1`). Do not open **Live tools** on stage: it calls Crustdata and Olostep.

## Reset

- **Back to the six cases:** press **Reset demo data** in the beige bar at the top of any dashboard page, then open
  `/demo?next=/cases/K-1041`. The data is rebuilt from `data/demo/` and no mail is sent.
- The reset is limited to 3 per hour for the whole site, not per visitor. If it says "reset recently", the data is
  still the starting data unless someone has played a case. Skip the reset and carry on from `/about`, which never changes.
- **Full restart:** Render dashboard, Manual Deploy, "Restart service". It rebuilds the demo data at boot.
- `/about` is read-only. If anything on the dashboard looks wrong, go back to `/about`.

## If the site or the network fails

Show the screenshots in `docs/backup/`, in this order (they are numbered):

1. `01-problem-and-principle.png`
2. `02` to `07`: the six cases after pressing **Make it try**, each with evidence, human card and safe next step
3. `08-two-parts.png`: the plan with no dates stays inactive
4. `09-results-top.png` and `10-results-full.png`: what was tested, on which version

Re-take them after any change to `/about` or `/results`:

```
uv run --with playwright python -m scripts.capture_backup
```
