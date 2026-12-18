# 血統エンジン（競馬予想アプリ）

中央競馬（JRA）のレースを、近走・血統・単勝オッズを合わせて評価する、個人開発のアプリです。
予想は発走前に保存し、結果が出たら必ず答え合わせします。どの材料が本当に効くのかを、結果で確かめるための道具です。

English summary is at the end.

## できること

- **出馬表と馬柱**：近走の成績、力の点（近走の着順を、そのとき戦った相手の強さで測り直した点）、父・母父・父系、5代血統とインブリード、厩舎の競馬場別の成績
- **予想と印**：単勝オッズが示す確率を出発点に、力の点や血統のルールを合わせて印を付けます。どの材料をどれだけ効かせるかは、過去の結果で確かめて決めます
- **買い目を組む**：馬連・馬単・ワイド・三連複・枠連などのフォーメーションとボックス、点数、合成オッズ。発売中は、画面を開いている間オッズを読み直します
- **答え合わせ**：発走前に保存した予想だけを、結果と払戻で答え合わせします（後出しになりません）
- **収支**：自分が「買った」と記録したレースの、使った額・払戻・差し引き
- **過去の結果**：保存してある結果ページから、着順と払戻を見ます（通信しません）

馬券の購入は自動化していません。

## 正直なところ

作者の答え合わせでは、今のところ、単勝オッズ（市場）より当たる予想にも、払戻率を超えて儲かる買い方にもなっていません。
馬券は20歳から。お金は自己責任でお願いします。

## 入っていないもの

公開にあたって、次のものは入れていません。

- **レースのデータ**（出馬表・結果・オッズ・馬の成績の控え）：各自で取得してください
- **本や雑誌から作った資料とルール**（産駒資料・種牡馬辞典・雑誌の記事など）：著作権があるためです。手元の資料から `rules/` にルールを書けば使えます（書き方は [rules/_schema.md](rules/_schema.md)）
- **個人の記録**（自分の印・買い目・収支）

`rules/` に入っているのは、書き方の説明と、JRA公式の結果から集計した重賞の傾向（画面に出すだけで、採点には使いません）だけです。
産駒資料の文を条件に結び付ける表（`scripts/md_condition_guide.py` の `PASSAGES`）も、公開版では空にしてあります。

## 動かし方

必要なもの：Python 3.14（標準ライブラリだけ）と Node.js（外部の部品なし。作者は 24 で動かしています）。
いくつかの道具は置き場所を `~/keiba` と決めているので、そこに置いてください。

```sh
git clone https://github.com/Chijimityan/keiba-pedigree-engine.git ~/keiba
cd ~/keiba
node web/server.mjs                 # http://127.0.0.1:5177
HOST=0.0.0.0 node web/server.mjs    # 同じ Wi-Fi の別の端末からも開く
```

Python 3.14 は自動で探します。別の場所にあるときは `KEIBA_PYTHON=/path/to/python3.14` で指定してください。

### データの取得

取得先（netkeiba・JRA公式・競馬ラボ）の利用規約を守り、間隔を空けてください。
netkeiba へは既定で1.5秒以上あけ、止められた合図（400・403・429）が返ったら30分はどこからも送りません。

```sh
python3.14 scripts/fetch_race.py 20261213                  # その日の重賞の出馬表・血統
python3.14 scripts/fetch_race.py 20261213 --all            # その日の全レース（重い）
python3.14 scripts/jra.py results 2026-12-06 2026-12-07    # JRA公式の結果を data/jra/ に
python3.14 scripts/form_rating.py update                   # 結果を足して力の点を作り直す
```

画面の「出馬表・馬情報を再同期」でも、出馬表と血統を取り直せます。

## 試験

```sh
python3.14 -B -m unittest discover -s tests -p 'test_*.py'
for f in tests/*.mjs; do node "$f" || break; done
```

公開版に入れた試験は、手元のデータがなくても通るものだけです（Python 268件、画面15本）。
`tests/regress.py` は、手元のデータで過去の不具合が戻っていないかを見る道具で、データが要ります。
不具合の直し方の決まりは [tests/WORKFLOW.md](tests/WORKFLOW.md) にあります。

## 構成

| 場所 | 中身 |
|---|---|
| `web/server.mjs` | 画面を出す小さなサーバー。計算は Python（`scripts/api.py`）を呼ぶ |
| `web/public/` | 画面（素の JavaScript） |
| `scripts/api.py` | 画面の裏の計算の入口（レース一覧・同期・解析・買い目・収支） |
| `scripts/engine.py` | ルール（`rules/*.toml`）をレースに当てる |
| `scripts/form_rating.py` | 力の点 |
| `scripts/netkeiba.py`・`jra.py`・`keibalab.py`・`odds.py` | 取得と読み取り |
| `scripts/lock_predictions.py`・`evaluate_predictions.py` | 発走前の保存と答え合わせ |
| `scripts/pnl.py` | 収支 |
| `rules/` | ルールの書き方と、重賞の傾向 |
| `tests/` | 試験 |

開発には Claude Code と Codex を使っています。

## ライセンス

MIT（[LICENSE](LICENSE)）。`web/public/vendor/qrcode-generator-1.4.4.js` は Kazuhiko Arase さんの MIT ライセンスのものです。

---

## English summary

**Pedigree Engine** is a personal web app for Japanese horse racing (JRA). It rates each runner from recent form (re-measured by the strength of the opponents it actually met), pedigree rules written in TOML, and the win odds. Predictions are saved before post time and checked against official results, so the app can show which inputs really help.

- Python 3.14 (standard library only), Node.js (no npm packages), plain JavaScript UI
- Clone to `~/keiba`, run `node web/server.mjs`, and open http://127.0.0.1:5177
- Not included: race data (fetch it yourself, and respect each site's terms and rate limits), rules and notes derived from copyrighted books and magazines, and personal betting records
- Honest status: so far, the author's own checks show that it does not beat the market odds, and no betting pattern found beats the takeout
- Tests: `python3.14 -B -m unittest discover -s tests -p 'test_*.py'` and `node tests/<name>.mjs`
- License: MIT
