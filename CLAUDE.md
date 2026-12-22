# CLAUDE.md

Diagnosis-Locked Receivables Agent. Python 3.12, package `dlra`, SQLite via stdlib.

```
uv sync
uv run pytest -q
uvx ruff check dlra tests
uv run python -m dlra.cli case.json     # {"bundle": CaseBundle, "diagnosis": Diagnosis, "now": ISO+offset}
uv run python -m scripts.replay_demo    # six demo cases end to end (scripted diagnosis, no mail)
uv run python -m scripts.make_demo_data # rebuild data/demo/ from data/demo/world.yaml
uv run python -m scripts.render_rules_md # rebuild the README rule table from rules.py
uv run python -m dlra.demo --mode keyword # data/demo/ through the real pipeline (drop --mode to use the model)
uv run uvicorn dlra.serve:create_app --factory  # dashboard, buyer page, webhook, API, /about
LLM_OFFLINE=1 uv run python -m eval.run --system all --set main && uv run python -m eval.report
```

## Lanes

- A (engine): `db.py schema.sql events.py engine.py rules.py policy.py gates.py reconcile.py promises.py
  scheduler.py outbox.py mcp_server.py` and their tests.
- B (intelligence, surfaces): `llm.py extract.py diagnose.py draft.py prompts/ eval/ web/` and integrations.
- C (data, content): `data/demo/`, holdout set, CSS polish, README prose, video. C never edits `rules.py`,
  `policy.py` or `prompts/`.

## Plugging in (lanes B and C)

- Diagnosis: pass `propose(bundle) -> Diagnosis` in `service.Deps`. Drafting: `draft(intent, bundle, facts) ->
  (subject, body, facts_text)`, replacing `engine.stub_draft`.
- Extraction and the buyer page write evidence through `service.record_input` and payments through
  `service.record_payment`, then call `service.dispatch`. The evidence field contract is at the top of
  `dlra/loader.py`. Never store an ungrounded extraction under those field names.
- Web: include `api.build_router(db_path, deps)`; start jobs with `scheduler.start(db_path, deps, mailer.send)`.
  Supplier decisions go through `service.decide_card`.
- `scripts/demo_world.py` is the engine-only stand-in (scripted diagnoses). `dlra/demo.py` reads `data/demo/` through
  `reconstruct` / `extract` / `diagnose` / `draft`. `tests/test_demo_data.py` keeps the files and the stand-in in agreement;
  `tests/test_demo_pipeline.py` pins the six outcomes from the files.
- Model calls go through `llm.complete_json` only. Tests use `llm.use(FakeLLM())` (tests/fake_llm.py); never write
  a stand-in answer into `cache/llm/`, which holds real provider answers only.
- Eval cases: format in `eval/README.md`. Regenerate the main set only before the freeze.
- Eval runs read `GEMINI_API_KEY` / `GROQ_API_KEY` from the environment only, not `.env`; without them the agent run
  quietly has no model (`model_unavailable_cases` = n). `eval.run_supplemental` refuses to overwrite a first run,
  so a rerun on a new freeze goes in a new `--output-dir`.
- Outbox: a message is claimed (`sending`) before the mailer gets it; one left in `sending` becomes `uncertain` and a
  `send_uncertain` card, never an automatic resend. Case runs hold a lease in `cases.running` (wall-clock time).
- Boot: the DB is kept; it is rebuilt only if missing, `PRAGMA user_version` != `db.SCHEMA_VERSION` or `RESET_ON_BOOT=1`.
  Bump `SCHEMA_VERSION` when `schema.sql` changes in a way `IF NOT EXISTS` cannot apply.
- Contacts: a `reply_from` verifies only if `extract.Email.authenticated` (the receiving server's Authentication-Results).
- Model badge: `llm.model_state(mode)` (live / exhausted / replay / off) is the only source for what pages say.
- Public demo: `DEMO_MODE=1` lets anyone into the dashboard through `/demo`. It must keep mail, payment links and
  uploads off (`tests/test_demo_mode.py`). Never add an action with an outside effect without a demo guard.
- People: `web/accounts.py` (storage, its own SQLite file) and `web/auth.py` (`PERMISSIONS`, `ROUTINE_CARDS`, `require`). Every new
  write route names its permission with `auth.require("...")` and gets a row in `LEAST` in `tests/test_accounts.py`. A new card kind
  needs a manager until it is added to `ROUTINE_CARDS`. A demo session opens only the demo team's file (`auth.team`); never open
  `app.state.staff_accounts` for one, and add `auth.not_in_demo` to anything that stores typed text others will see.
  `cards.decided_by` holds a user id (or `api`); pages turn it into a name.
- Live tools: `/tools` (`web/routes_tools.py`) lets a demo visitor run one Crustdata and one Olostep lookup. It is the one outside
  effect the demo allows, because it only reads: a result is shown and never stored on a case. It spends the owner's credits, so
  `PER_VISITOR` and `PER_DAY` cap it. Keep both caps, and never wire a lookup result into a case without going through `policy`.
- Colours: cobalt `#0C45B0` means allowed, terracotta `#7A3E26` means refused, sand `#DFBFA0` fills blocks, on white
  pages. Cobalt and sand surfaces re-point the CSS role tokens. Re-render `about_assets/og.png` when the hero changes.
- UI: Ledger and Gate are `dlra.about.mascot()` (SVGs in `dlra/about_assets/mascots/`), on the buyer page only for a demo-session visitor, never for a real buyer. The CSP
  allows no inline style or script, so state is expressed as CSS classes (see the rail, `templates/_ui.html`). The
  guided tour in `web/static/app.js` points at demo case ids and `data-tour` attributes; every step has a `simple` and a
  `regular` wording, and both must stay true.
- Public pages: `dlra/about.py` and `dlra/about_assets/` (`/about`, 404, robots.txt, security headers). The web app
  calls `about.install(app)`. Its CSP is `default-src 'self'`: pages that load htmx from cdnjs must widen it.
- README: the rule table is generated; `tests/test_readme.py` fails if it drifts. Update "Build status" when a part lands.
- Holdout procedure: `eval/cases/holdout/README.md`. AI assistants working on this repo must not write or label cases.
  One exception, at the owner's request (2026-12-18): the v8 blind set (`eval/cases/blind/`) was written by a
  fresh-context agent that read only the case format and the rules. Do not repeat it without the owner asking again.
- Demo sources: edit `data/demo/world.yaml`, rerun the generator, commit the output. Never edit generated files.
- `eval/scenario_spec.yaml` is draft 1, for B to review. The holdout set is written by hand after the freeze,
  by a person who wrote neither the rules nor the prompts.

## Invariants

- `dlra/models.py` is the shared interface. Change it only with the team.
- Money is integer paise. Timestamps are stored in UTC.
- Every action goes through `policy.authorise` (pure). The LLM never picks an action or a date.
- Rule IDs in `rules.py` are numbered by position: append, never reorder.
- `events` is append-only (enforced by database triggers).
- All data is synthetic. The repo is public.
