#!/bin/bash
# フェーズ2: 重賞だけを過去2年ぶん集める。
# 条件付きルール（芝2200のサドラー、東京の母父SS、菊花賞のハーツクライ等）は
# 重賞でしか発火しないため、直近5週では母数がまったく足りない。
set -u
cd "$(dirname "$0")/.."
log(){ echo "[$(date +%m/%d %H:%M:%S)] $*"; }

# フェーズ1が終わるまで待つ（netkeibaへの同時アクセスを避ける）
while pgrep -f "backtest.py|fetch_race.py" >/dev/null 2>&1; do sleep 30; done
log "フェーズ1完了を確認。重賞の収集を開始"

python3 scripts/backtest.py --range 20240901 20260910 --grade

log "=== 重賞収集 完了 ==="
python3 scripts/calibrate.py
echo
echo "################ 重賞のみで再較正 ################"
python3 scripts/calibrate.py --grade
echo
echo "################ 過学習チェック ################"
python3 scripts/calibrate.py --split
