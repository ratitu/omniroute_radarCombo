#!/usr/bin/env python3
"""Daily OmniRoute Radar run: download catalog, probe free models, refresh radarCombo, verify.
Workdir-agnostic (runs in the directory containing this script). Requires OMNIROUTE_API_KEY env.
"""
import json, os, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import requests

WORK = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("OMNIROUTE_BASE_URL", "http://localhost:20128")
FEED = "https://radar.omniroute.online/v1/catalog/latest"
KEY = os.environ.get("OMNIROUTE_API_KEY")
if not KEY:
    sys.exit("ERROR: OMNIROUTE_API_KEY is not set (export it or source .env.local)")
H = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
LOG_LINES = []

def log(msg=""):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    LOG_LINES.append(msg)

def get(path):
    r = requests.get(BASE + path, headers=H, timeout=30)
    r.raise_for_status()
    return r.json()

def write_log():
    with open(os.path.join(WORK, "radar_run.log"), "w") as f:
        f.write("\n".join(LOG_LINES) + "\n")

# --- Step 1: download + validate catalog ---
log("=== RADAR RUN ===")
log(f"Time (UTC): {datetime.now(timezone.utc).isoformat()}")
log(f"Workdir: {WORK}")
log("")
log("1) CATALOG")
r = requests.get(FEED, headers={"x-omniroute-radar-schema": "2"}, timeout=60)
r.raise_for_status()
headers_text = f"HTTP/{r.raw.version/10:.1f} {r.status_code} {r.reason}\n" if getattr(r, 'raw', None) else f"HTTP/2 {r.status_code} \n"
# rebuild a simple headers text; prefer real raw status when available
# requests doesn't expose HTTP/2 status line; reconstruct minimally
status_line = f"HTTP/2 {r.status_code} "
hdr_lines = [status_line]
for k, v in r.headers.items():
    hdr_lines.append(f"{k}: {v}")
headers_text = "\n".join(hdr_lines) + "\n"
open(os.path.join(WORK, "headers.txt"), "w", encoding="utf-8").write(headers_text)
open(os.path.join(WORK, "catalog.json"), "wb").write(r.content)
cat = r.json()

assert r.status_code == 200
assert "x-omniroute-feed-signature" in r.headers, "missing feed signature"
ver = r.headers.get("x-omniroute-feed-version")
tier = r.headers.get("x-omniroute-feed-tier", "?")
assert cat.get("schemaVersion") == 2, f"schemaVersion={cat.get('schemaVersion')}"
assert ver == cat.get("version"), f"version header={ver} catalog={cat.get('version')}"
assert cat["counts"]["providers"] == len(cat["providers"]), "provider count mismatch"
gen = datetime.fromisoformat(cat["generatedAt"].replace("Z", "+00:00"))
age_h = (datetime.now(timezone.utc) - gen).total_seconds() / 3600
assert age_h < 48, f"catalog is {age_h:.1f}h old"
models_actual = len(cat["models"])
models_declared = cat["counts"]["models"]
count_mismatch = models_declared != models_actual
log(f"   version: {cat['version']}")
log(f"   generatedAt: {cat['generatedAt']}")
log(f"   schemaVersion: {cat['schemaVersion']}")
log(f"   counts.models (declared): {models_declared}")
log(f"   counts.models (actual len(models)): {models_actual}")
log(f"   counts.providers (declared/actual): {cat['counts']['providers']}/{len(cat['providers'])}")
log(f"   feed tier: {tier}")
log(f"   feed version header: {ver}")
log(f"   signature header present: True")
log(f"   age: {age_h:.2f}h (<48h)")
if count_mismatch:
    log(f"   NOTE: declared counts.models ({models_declared}) != actual len(models) ({models_actual}); proceeding on actual content.")
log("")

# --- Step 2: gateway surface ---
log("2) GATEWAY SURFACE")
api = get("/api/models").get("models", [])
conns = get("/api/providers").get("connections", [])
active = {c["provider"] for c in conns if c.get("isActive")}
log(f"   /api/models: {len(api)} models")
log(f"   /api/providers: {len(conns)} connections, {len(active)} active")
log(f"   active: {sorted(active)}")
log("")

# --- Step 3: build candidates ---
log("3) CANDIDATES")
ALIASES = {"bzl": "bazaarlink", "cinf": "cheaperinference", "cx": "codex",
           "ds": "deepseek", "g4fpol": "g4f-pollinations", "tr": "trae"}
def canonical(prefix): return ALIASES.get(prefix, prefix)

free = [m for m in cat["models"] if m.get("enabled") and m.get("freeType") != "discontinued"]
excluded_avoid = [f"{m['provider']}/{m['modelId']}" for m in free if m.get("tosRisk") == "avoid"]
free = [m for m in free if m.get("tosRisk") != "avoid"]
json.dump(excluded_avoid, open(os.path.join(WORK, "radar_excluded_avoid.json"), "w"), indent=2)

api_by_model = {}
for g in api:
    key = (canonical(g.get("provider", "")), g.get("model", "").lower())
    api_by_model.setdefault(key, []).append(g)

cands = {}
for m in free:
    prov, mid = m["provider"], m["modelId"]
    if prov not in active:
        continue
    base = f"{prov}/{mid}"
    cands[base] = {"model": base, "source": "catalog", "catalog_provider": prov,
                   "catalog_model": mid, "freeType": m.get("freeType"), "api_available": None}
    for g in api_by_model.get((prov, mid.lower()), []):
        cands[g["fullModel"]] = {"model": g["fullModel"], "source": "gateway-alias",
                                 "catalog_provider": prov, "catalog_model": mid,
                                 "freeType": m.get("freeType"), "api_available": g.get("available")}

candidates = sorted(cands.values(), key=lambda c: c["model"])
open(os.path.join(WORK, "radar_candidates.txt"), "w").write("\n".join(c["model"] for c in candidates) + "\n")
from collections import Counter
src_counts = Counter(c["source"] for c in candidates)
prov_counts = Counter(c["catalog_provider"] for c in candidates)
log(f"   free+enabled(no-discontinued): {len([m for m in cat['models'] if m.get('enabled') and m.get('freeType')!='discontinued'])}")
log(f"   excluded tosRisk==avoid: {len(excluded_avoid)}")
log(f"   total candidates probed: {len(candidates)} (catalog={src_counts.get('catalog',0)} gateway-alias={src_counts.get('gateway-alias',0)})")
log(f"   by provider: {dict(prov_counts)}")
log("")

# --- Step 4: probe ---
log("4) PROBE")
out_path = os.path.join(WORK, "radar_test_results.jsonl")
lock = threading.Lock()

def probe(c):
    model = c["model"]
    payload = {"model": model, "messages": [{"role": "user", "content": "Reply with exactly: OK"}], "max_tokens": 32}
    last = None
    for attempt in (1, 2):
        t0 = time.time()
        try:
            r = requests.post(BASE + "/v1/chat/completions", headers=H, json=payload, timeout=120)
        except Exception as e:
            last = {"status": "fail", "reason": "timeout_or_connection", "message": str(e)[:300], "latency_ms": int((time.time()-t0)*1000)}
            break
        dt = int((time.time() - t0) * 1000)
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:300]}
        if r.status_code == 200:
            choices = body.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            text = (msg.get("content") or "") + (msg.get("reasoning_content") or "")
            if choices and text.strip():
                return {**c, "status": "working", "http": 200, "latency_ms": dt, "sample": text.strip()[:120], "checked_at": datetime.now(timezone.utc).isoformat()}
            return {**c, "status": "fail", "reason": "empty_response", "http": 200, "latency_ms": dt, "message": json.dumps(body)[:300], "checked_at": datetime.now(timezone.utc).isoformat()}
        err = body.get("error") or {}
        code = err.get("code") or (body.get("diagnostics") or {}).get("terminalReason")
        msg = err.get("message") or body.get("message") or json.dumps(body)[:300]
        if (r.status_code == 400 and attempt == 1 and "max_tokens" in str(msg) and "max_tokens" in payload):
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            continue
        if r.status_code == 429 and attempt == 1:
            wait = body.get("retry_after") or 3
            time.sleep(min(float(wait), 10))
            last = {"status": "fail", "reason": "quota_429", "http": 429, "code": code, "message": msg[:300], "latency_ms": dt}
            continue
        reason = {401: "no_credentials", 402: "quota_402", 403: "forbidden", 404: "model_not_found", 429: "quota_429"}.get(r.status_code, "http_error")
        if r.status_code == 400 and code == "bad_request":
            reason = "bad_request"
        return {**c, "status": "fail", "reason": reason, "http": r.status_code, "code": code, "message": str(msg)[:300], "latency_ms": dt, "checked_at": datetime.now(timezone.utc).isoformat()}
    return {**c, "status": "fail", "reason": (last or {}).get("reason", "unknown"), "http": (last or {}).get("http"), "code": (last or {}).get("code"), "message": (last or {}).get("message"), "latency_ms": (last or {}).get("latency_ms"), "checked_at": datetime.now(timezone.utc).isoformat()}

results = []
with ThreadPoolExecutor(max_workers=6) as ex, open(out_path, "w") as fh:
    futs = [ex.submit(probe, c) for c in candidates]
    for i, fu in enumerate(as_completed(futs), 1):
        res = fu.result()
        results.append(res)
        with lock:
            fh.write(json.dumps(res) + "\n")
            fh.flush()
        status = "OK" if res["status"] == "working" else f"FAIL({res.get('reason')}/{res.get('http')})"
        log(f"   [{i}/{len(candidates)}] {status} {res['model']}")

results.sort(key=lambda r: (r["status"] != "working", r.get("catalog_provider") or r["model"].split("/")[0], r["model"]))
json.dump(results, open(os.path.join(WORK, "radar_test_results.json"), "w"), indent=2)
working = [r for r in results if r["status"] == "working"]
open(os.path.join(WORK, "radar_working_models.txt"), "w").write("\n".join(r["model"] for r in working) + "\n")
fail = Counter(r.get("reason", "?") for r in results if r["status"] != "working")
byprov = Counter(r["model"].split("/")[0] for r in working)
log("")
log(f"   working: {len(working)} / {len(results)}")
log(f"   failures by reason: {dict(fail)}")
log(f"   working by provider: {dict(byprov)}")
log("")

# --- Step 5: create/update radarCombo ---
log("5) RADARCOMBO")
if not working:
    log("   ABORT: zero working models; radarCombo NOT created/updated.")
    write_log()
    sys.exit(2)

models = [{"kind": "model", "model": r["model"], "providerId": r["model"].split("/")[0], "weight": 0} for r in working]
combos = get("/api/combos").get("combos", [])
existing = next((c for c in combos if c["name"] == "radarCombo"), None)
if existing:
    resp = requests.patch(f"{BASE}/api/combos/{existing['id']}", headers=H, json={"models": models}, timeout=60)
    action = "UPDATED"
    combo_id = existing["id"]
else:
    body = {"name": "radarCombo", "strategy": "least-used", "models": models, "config": {"maxRetries": 3, "retryDelayMs": 500}}
    resp = requests.post(f"{BASE}/api/combos", headers=H, json=body, timeout=60)
    action = "CREATED"
    try:
        combo_id = resp.json().get("id")
    except Exception:
        combo_id = None
log(f"   action: {action} (HTTP {resp.status_code})")
log(f"   combo id: {combo_id}")
log(f"   member count: {len(models)}")
if resp.status_code not in (200, 201):
    log(f"   ERROR body: {resp.text[:500]}")
    write_log()
    sys.exit(3)
log("")

# --- Step 6: verify end-to-end ---
log("6) VERIFICATION")
# confirm via /v1/combos
v = requests.get(BASE + "/v1/combos", headers=H, timeout=30).json()
combo = next((x for x in (v.get("data") or []) if x["name"] == "radarCombo"), None)
if not combo:
    log("   FAIL: radarCombo missing from /v1/combos")
    write_log(); sys.exit(4)
log(f"   /v1/combos confirms radarCombo members={len(combo.get('models') or [])}")

def verify_once():
    vr = requests.post(BASE + "/v1/chat/completions", headers=H,
                       json={"model": "radarCombo", "messages": [{"role": "user", "content": "Reply with exactly: RADAR-OK"}], "max_tokens": 32},
                       timeout=120)
    try:
        vb = vr.json()
    except Exception:
        vb = {"raw": vr.text[:300]}
    text = ""
    if vr.status_code == 200:
        choices = vb.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        text = (msg.get("content") or "") + (msg.get("reasoning_content") or "")
    return vr.status_code, vb, text.strip()

status, vb, text = verify_once()
log(f"   attempt 1: HTTP {status} non_empty={bool(text)}")
if status != 200 or not text:
    log(f"   response: {json.dumps(vb)[:500]}")
    # try to prune bad members per diagnostics, then retry once
    diag = (vb.get("diagnostics") or {})
    skipped = diag.get("skippedTargets") or []
    bad = set()
    for s in skipped:
        reason = (s.get("reason") or s.get("code") or "").lower()
        mid = s.get("model") or s.get("id")
        if any(x in reason for x in ["not_found", "no_credentials", "provider_not_configured", "not_configured"]):
            if mid: bad.add(mid)
    # also check error code
    err_code = ((vb.get("error") or {}).get("code") or "").lower()
    if bad and working:
        pruned = [m for m in models if m["model"] not in bad]
        if pruned and len(pruned) < len(models):
            log(f"   pruning {len(models)-len(pruned)} bad members from diagnostics: {sorted(bad)}")
            # need combo id
            cid = combo_id or combo.get("id")
            if cid:
                requests.patch(f"{BASE}/api/combos/{cid}", headers=H, json={"models": pruned}, timeout=60)
                status, vb, text = verify_once()
                log(f"   attempt 2 (after prune): HTTP {status} non_empty={bool(text)}")
    if status != 200 or not text:
        log("   VERDICT: FAIL (no passing verification)")
        write_log(); sys.exit(5)

sample = text[:120].replace("\n", " ")
log(f"   sample: {sample}")
log("   VERDICT: PASS (HTTP 200 + non-empty completion)")
log("")

# --- Step 7: report summary ---
log("7) SUMMARY")
log(f"   working: {len(working)} / {len(results)}")
log(f"   working by provider: {dict(byprov)}")
log(f"   radarCombo: {action} id={combo_id} members={len(models)}")
log("   members:")
for r in working:
    log(f"     - {r['model']}")
log("   excluded tosRisk==avoid (active-provider): " + ", ".join(e for e in excluded_avoid if e.split('/')[0] in active) or "(none)")
log("   No combo other than radarCombo modified. No destructive commands.")
write_log()
log(f"\nLog written to {os.path.join(WORK,'radar_run.log')}")
