# ルールの書き方

ルールは TOML で書く（Python 3.14 標準の `tomllib` で読める。外部パッケージ不要）。
**散文で書かない。** 散文にすると毎回Claudeが手で解釈することになり、再現性が消える。

## フィールド

| キー | 必須 | 意味 |
|---|---|---|
| `id` | ○ | 全ファイル通してユニーク。`<出典>-<内容>` の形 |
| `claim` | ○ | 日本語の主張文。原文に近い形で |
| `confidence` | ○ | `high`＝母数つき集計あり / `mid`＝具体例複数・母数なし / `low`＝対談・印象論 |
| `derived` | | `true` なら**原文そのものではなくClaudeの解釈**。既定 false |
| `kind` | ○ | 下表 |
| `effect` | ○ | スコア寄与。プラス＝買い材料、マイナス＝消し材料 |
| `when` | | 適用条件。省略＝全レース |
| `match` | | 判定内容。`kind` ごとに形が違う |
| `status` | ○ | `active`＝判定できる / `needs_data`＝データ不足で判定不能 |
| `missing` | | `needs_data` のとき何が足りないか |
| `checked` | | `race_reference` で、資料のあとの結果で確かめた要約（画面の「資料のあと：」に出すだけ。採点には使わない。2026-11-04） |
| `conflicts` | | 衝突する他ルールの `id` 配列 |
| `source_loc` | | 原本の位置（ページ等） |
| `verified` | | 検証結果。`score.py` が埋める。手で書かない |

## kind と match の形

| kind | match の例 | 意味 |
|---|---|---|
| `ancestor` | `{ name = "Sadler's Wells", within_gen = 5 }` | 5代血統表にその祖先がいるか |
| `sire` | `{ name = "ハーツクライ" }` | 父が一致するか |
| `bms` | `{ name = "アグネスタキオン" }` | 母父が一致するか |
| `sireline` | `{ name = "キングカメハメハ", within_gen = 3 }` | 父系の上流にいるか |
| `female_family` | `{ name = "フェアリードール", within_gen = 5 }` | 母系にいるか（母方のみ探索） |
| `inbreeding` | `{ ratio_gt = 37.5 }` / `{ ratio_between = [12.5, 37.5] }` | 最濃クロスの血量(%) |
| `no_cross` | `{}` | 5代クロスが全く無い |
| `lastrace` | `{ race_in = ["天皇賞(春)"], finish_max = 3 }` | 前走条件 |

## when の形

```toml
when = { surface = "芝", distance_min = 2100, distance_max = 2300, grade = ["GI","GII","GIII"], venue = ["中山"] }
```

省略したキーは「問わない」。

## 守ること

1. **原本を `sources/` に置いてから書く。** 出典を辿れない主張は入れない
2. **母数が書かれていないものを `high` にしない**
3. **自分で補間したら `derived = true` を付ける**
4. `verified` は手で書かない。レース結果による検証だけが埋める
