#!/usr/bin/env bash
# Start a FRESH paper campaign (dry-run only, no live orders) from jev_trading/data/experiment.json.
#  - preflights the Jev/OpenRouter key (refuses to start if expired/invalid unless SKIP_KEY_CHECK=1)
#  - archives previous scratch books by MOVING out/{crypto,stock} -> out/archive/ (never deletes)
#  - stamps out/campaign.json + logs/campaigns/<campaign_id>_<PT ts>.json (new file, git-tracked)
#  - starts crypto + stock smokes detached (setsid nohup) so they survive the shell, + dashboard :8787
# Usage: OPENROUTER_API_KEY=... scripts/start_campaign.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
EXP=jev_trading/data/experiment.json
CAMPAIGN_ID=$(python3 -c "import json;print(json.load(open('$EXP'))['campaign_id'])")
DURATION=${CAMPAIGN_DURATION_S:-$(python3 -c "import json;print(int(json.load(open('$EXP'))['campaign']['duration_s']))")}
DASH_PORT=${JEV_DASH_PORT:-8787}
export JEV_OUT_ROOT="$ROOT/out" JEV_DASH_PORT="$DASH_PORT"
KEY="${OPENROUTER_API_KEY:-${TYPESAFE_API_KEY:-}}"
if [[ -z "$KEY" ]]; then
  echo "BLOCKED: set OPENROUTER_API_KEY (or TYPESAFE_API_KEY)" >&2; exit 2
fi
if [[ "${SKIP_KEY_CHECK:-0}" != "1" ]]; then
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 15 -H "Authorization: Bearer $KEY" https://openrouter.ai/api/v1/key || echo 000)
  if [[ "$code" != "200" ]]; then
    echo "BLOCKED: OpenRouter key check returned HTTP $code (expired/invalid key) — not starting campaign" >&2; exit 3
  fi
fi
if pgrep -f "jev_trading.smoke (crypto|stock)" >/dev/null && [[ "${ALLOW_CONCURRENT:-0}" != "1" ]]; then
  echo "BLOCKED: a smoke is already running (pgrep -af jev_trading.smoke); stop it first" >&2; exit 4
fi
TS="$(TZ=America/Los_Angeles date +%Y%m%d_%H%M%S)"
mkdir -p out/archive logs/campaigns
for m in crypto stock; do
  if [[ -d "out/$m" ]]; then mv "out/$m" "out/archive/${m}_${TS}"; fi
done
if [[ -f out/campaign.json ]]; then cp out/campaign.json "out/archive/campaign_${TS}.json"; fi

python3 - "$CAMPAIGN_ID" "$DURATION" "$TS" <<'PY'
import json, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
cid, dur, ts = sys.argv[1], int(sys.argv[2]), sys.argv[3]
exp = json.loads(Path("jev_trading/data/experiment.json").read_text())
start = datetime.now(timezone.utc)
end = start + timedelta(seconds=dur)
pt = ZoneInfo("America/Los_Angeles")
camp = {
    "campaign": cid,
    "experiment": exp.get("name"),
    "iteration": exp.get("iteration"),
    "started_ts": start.isoformat(),
    "ends_ts": end.isoformat(),
    "started_pt": start.astimezone(pt).strftime("%Y-%m-%d %H:%M:%S %Z"),
    "ends_pt": end.astimezone(pt).strftime("%Y-%m-%d %H:%M:%S %Z"),
    "duration_s": dur,
    "markets": ["crypto", "stock"],
    "primary_by_market": exp.get("primary_by_market"),
    "cost_model": exp.get("cost_model"),
    "success_criterion": exp.get("success_criterion"),
    "residual": exp.get("residual"),
    "baselines": exp.get("baselines"),
    "note": "Paper only. Fresh $10k books. CHANGE => new campaign id + restart; JSONL append-only.",
}
Path("out/campaign.json").write_text(json.dumps(camp, indent=2, ensure_ascii=False))
Path(f"logs/campaigns/{cid}_{ts}.json").write_text(json.dumps(camp, indent=2, ensure_ascii=False))
print(json.dumps({k: camp[k] for k in ("campaign", "started_pt", "ends_pt")}, ensure_ascii=False))
PY

export OPENROUTER_API_KEY="$KEY"
declare -A PIDS
for m in crypto stock; do
  setsid nohup python3 -u -m jev_trading.smoke "$m" --duration "$DURATION" > "out/${m}.run.log" 2>&1 < /dev/null &
  PIDS[$m]=$!
done
DASH_PID=""
if ! curl -s -m 3 -o /dev/null http://127.0.0.1:${DASH_PORT}/api/snapshot; then
  setsid nohup python3 -u dashboard/server.py > out/dashboard.log 2>&1 < /dev/null &
  DASH_PID=$!
else
  DASH_PID=$(pgrep -f "dashboard/server.py" | head -1 || true)
fi
python3 - "${PIDS[crypto]}" "${PIDS[stock]}" "${DASH_PID:-0}" <<'PY'
import json, sys
from pathlib import Path
c, s, d = (int(x or 0) for x in sys.argv[1:4])
Path("out/campaign_pids.json").write_text(json.dumps({"crypto": c, "stock": s, "dashboard": d}, indent=2))
print(json.dumps({"crypto": c, "stock": s, "dashboard": d}))
PY
echo "started campaign $CAMPAIGN_ID (paper only). logs: out/{crypto,stock}.run.log · dashboard http://127.0.0.1:${DASH_PORT}"
