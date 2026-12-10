# AGENTS.md

## What this is
- Artifact/workdir for the OmniRoute Radar daily run (not a git repo; no build/test/lint toolchain).
- Source of truth for the procedure: `radar_prompt.txt`. Daily automation entrypoint: `run_radar.sh` → `run_radar.py` (workdir-agnostic; runs in its own dir).

## Daily run
- Manual: `./run_radar.sh` (loads `.env.local` if present). Logs to `radar_run.log` (overwritten each run).
- Cron (installed): `15 4 * * * /home/ratitu/claude/omniroute_radarCombo/run_radar.sh >> /home/ratitu/claude/omniroute_radarCombo/cron.log 2>&1` (`# omniroute-radarCombo daily`).
- Requires `OMNIROUTE_API_KEY` (in env or `.env.local`, chmod 600; never print/log). Optional `OMNIROUTE_BASE_URL` (default `http://localhost:20128`); gateway must be up.

## Run facts (verified)
- Feed: `https://radar.omniroute.online/v1/catalog/latest` with header `x-omniroute-radar-schema: 2`.
- Artifacts: `catalog.json`, `headers.txt`, `radar_candidates.txt`, `radar_excluded_avoid.json`, `radar_test_results.jsonl`, `radar_test_results.json`, `radar_working_models.txt`, `radar_run.log`.

## Gateway/API quirks (easy to get wrong)
- `GET /v1/models` returns **combos only** (not provider models). Use `GET /api/models` for the gateway model catalog (`provider`, `model`, `fullModel`, `available`, `supportsVision`).
- `POST /v1/combos` is 405 (read-only). Create via `POST /api/combos`, update via `PATCH /api/combos/{id}`, read via `GET /api/combos` or `/v1/combos`.
- `/api/models` `available:true` is not proof of work; model strings can differ from catalog ids. Probe both catalog and gateway-alias forms.
- Provider prefix aliases (gateway → canonical): `bzl→bazaarlink`, `cinf→cheaperinference`, `cx→codex`, `ds→deepseek`, `g4fpol→g4f-pollinations`, `tr→trae`. Alias prefixes are valid in model strings.

## Hard rules / verification (enforced by script)
- Never claim a model works without a live HTTP 200 + non-empty completion (`content` or `reasoning_content`).
- Candidates = catalog-free models (`enabled==true`, `freeType!="discontinued"`), scoped by active provider; `tosRisk=="avoid"` excluded. Never infer "free" by name alone.
- `max_tokens >= 16`. At most 1 retry/model: 429 honors `retry_after` (cap 10s); 400 rejecting `max_tokens` retries once with `max_completion_tokens`.
- If zero models work, do NOT create/overwrite `radarCombo`. Never modify/delete any combo other than `radarCombo`.
- `radarCombo` member: `{"kind":"model","model":"<exact working model string>","providerId":"<prefix before first '/'>","weight":0}`; strategy `least-used`.
- End-to-end verification required: `POST /v1/chat/completions` `model:"radarCombo"` must return HTTP 200 + non-empty completion; on failure prune bad members per diagnostics and retry once, else exit non-zero.

## Known observed gotcha
- Catalog may declare `counts.models` != actual `len(models)` (2026-12-10 `2026.12.10.1083`: 710 vs 681). Script warns and proceeds on actual content (do not hard-fail on this mismatch).
