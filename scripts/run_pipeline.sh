#!/bin/bash
# 逐次実行パイプライン。netkeibaへの同時アクセスを避けるため、必ず1本ずつ走らせる。
set -u
cd "$(dirname "$0")/.."
log(){ echo "[$(date +%H:%M:%S)] $*"; }

# 先行ジョブが走っていれば終わるまで待つ
while pgrep -f "backtest.py|fetch_race.py" >/dev/null 2>&1; do sleep 20; done
log "先行ジョブなし。開始"

log "=== 1. 9/12 の出馬表・血統を取得 ==="
python3 scripts/fetch_race.py 20260912 --all

log "=== 2. 過去レースのバックテスト（較正データ収集） ==="
for d in 20260906 20260905 20260830 20260829 20260823 20260822 20260816 20260815; do
  log "--- $d ---"
  python3 scripts/backtest.py "$d"
done

log "=== 全日程 完了 ==="
python3 scripts/calibrate.py 2>/dev/null || true
