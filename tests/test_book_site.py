"""新種牡馬の作業MDに netkeiba で数えた資料のあとの成績と通算を足し、通算を点に使うこと（2026-11-02 追加）。

ユーザー「この二つのMDの精度あげて」（エフフォーリア・カラヴァッジオ）。誌面の部分は変えず、誌面の表と netkeiba の数が
全セル一致したときだけ書く。取り込みは「## 追記：通算」の表で距離別などを読み、誌面の読み取りは book_only に残す。
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import book_recent as br
import book_site as bs
import import_stallion_book as ib

BOOK = """# テスト産駒傾向

## データ

### 最適コース

| 性別 | コース |
| --- | --- |
| 牡 | 東京芝1600 |

### クラス別成績

| クラス | 牡馬 | 牝馬 |
| --- | --- | --- |
| 新馬 | 1-0-0-1 | 0-0-0-1 |
| 未勝利 | 0-0-0-0 | 0-0-0-0 |
| OPEN | 0-0-0-0 | 0-0-0-0 |

### 距離別成績

| 距離 | 牡馬 | 牝馬 |
| --- | --- | --- |
| 〜芝1200 | 0-0-0-0 | 0-0-0-0 |
| 芝1400 | 0-0-0-0 | 0-0-0-0 |
| 〜芝1600 | 1-0-0-1 | 0-0-0-1 |
| 芝1800〜 | 0-0-0-0 | 0-0-0-0 |
| ダート | 0-0-0-0 | 0-0-0-0 |

### 人気別回収率

| 人気 | 単勝回収率 | 複勝回収率 | 着度数 |
| --- | --- | --- | --- |
| 1人気 | 250% | 120% | 1-0-0-0 |
| 2〜4人気 | 0% | 0% | 0-0-0-1 |
| 5人気〜 | 0% | 0% | 0-0-0-1 |

### 枠順別連対数

| 枠順 | 連対数 |
| --- | --- |
| 1〜3枠 | 1回 |
| 4〜6枠 | 0回 |
| 7、8枠 | 0回 |
"""


def run(d, sex, surface, dist, rank, ninki, waku, win=0, place=0, cls="新馬", src="netkeiba出走レース一覧", name="馬"):
    return {"date": d, "race_id": "2026%s01" % d.replace("-", "")[2:], "venue": "東京", "R": 1, "race_name": "2歳新馬",
            "class": cls, "surface": surface, "distance": dist, "turn": "左", "going": "良", "horse_id": name + d,
            "name": name, "sex": sex, "sexage": sex + "2", "bms": "キズナ", "breeder": "", "waku": waku, "umaban": waku,
            "ninki": ninki, "odds": 2.0, "status": "finished", "rank": rank, "raw": str(rank), "field": 10,
            "jockey": "騎手", "win_pay": win, "place_pay": place, "source": src}


STARTS = [run("2026-07-05", "牡", "芝", 1600, 1, 1, 2, 250, 120), run("2026-07-12", "牡", "芝", 1600, 5, 3, 5),
          run("2026-08-02", "牝", "芝", 1600, 8, 7, 8),
          run("2026-09-06", "牝", "芝", 1800, 2, 2, 4, 0, 150, "未勝利"),
          run("2026-10-31", "牡", "ダ", 1400, 1, 5, 7, 900, 300, "未勝利", src="netkeibaのレース一覧＋結果ページ＋産駒一覧")]


class BookSite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base / "sources/stallions").mkdir(parents=True)
        (self.base / "data/book_site").mkdir(parents=True)
        self.md = self.base / "sources/stallions/テスト.md"
        self.md.write_text(BOOK, encoding="utf-8")
        data = {"name": "テスト", "until": "2026-11-01", "list_newest": "2026-10-25", "offspring": 5, "starts": STARTS}
        (self.base / "data/book_site/テスト.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.store = self.base / "book_recent.json"
        self.store.write_text(json.dumps({"2026-10-31": [{
            "date": "2026-10-31", "race_id": "202605041001", "venue": "東京", "R": 1, "race_name": "2歳未勝利",
            "class": "未勝利", "surface": "ダ", "distance": 1400, "turn": "左", "going": "良", "sire": "テスト",
            "horse_id": "x", "name": "アプリの馬", "sexage": "牡2", "jockey": "騎手", "ninki": 5, "odds": "9.0",
            "rank": 1, "status": "finished", "raw": "1"}]}, ensure_ascii=False), encoding="utf-8")
        for p in (patch.object(bs, "BASE", str(self.base)), patch.object(bs, "OUT", str(self.base / "data/book_site")),
                  patch.dict(bs.SIRES, {"テスト": {"id": "x", "years": [2026], "book_until": "2026-08-31"}}),
                  patch.object(br, "STORE", str(self.store))):
            p.start()
            self.addCleanup(p.stop)

    def render(self):
        with contextlib.redirect_stdout(io.StringIO()):
            bs.render("テスト")

    def test_verify_matches_book_and_flags_any_cell(self):
        self.assertEqual(bs.verify("テスト", STARTS, "2026-08-31"), [])
        self.assertNotEqual(bs.verify("テスト", STARTS, "2026-09-30"), [])        # 締切を過ぎると合わない
        self.md.write_text(BOOK.replace("| 1人気 | 250% |", "| 1人気 | 251% |"), encoding="utf-8")
        bad = bs.verify("テスト", STARTS, "2026-08-31")
        self.assertEqual([(b["table"], b["row"], b["col"]) for b in bad], [("人気別回収率", "1人気", "単勝回収率")])
        with self.assertRaises(SystemExit):                                       # 合わなければ書かない
            self.render()
        self.assertNotIn("## 追記：", self.md.read_text(encoding="utf-8"))

    def test_render_keeps_book_bytes_and_import_scores_total(self):
        self.md.write_text(BOOK + "\n" + "## 追記：9月以降の2歳戦（原文外・netkeibaで集計）\n\n古い節\n", encoding="utf-8")
        br.write_md(str(self.md), json.loads(self.store.read_text(encoding="utf-8"))["2026-10-31"])
        self.assertIn(br.HEAD, self.md.read_text(encoding="utf-8"))
        self.render()
        md = self.md.read_text(encoding="utf-8")
        book, add = ib.split_addenda(md)
        self.assertEqual(book, BOOK)                                              # 誌面は1バイトも変えない
        self.assertTrue(add.startswith(bs.HEAD_AFTER))
        self.assertIn("全走を収録：2026-09-01〜2026-11-01", add)
        self.assertNotIn("古い節", add)                                           # 11/1の節は置き換え
        self.assertNotIn(br.HEAD, add)                                            # アプリで集計した10/31は重なるので外す
        self.assertEqual(add.count(bs.HEAD_TOTAL), 1)
        self.render()
        self.assertEqual(self.md.read_text(encoding="utf-8"), md)                 # 書き直しても同じ
        d = ib.parse(md, "テスト")
        self.assertEqual(d["source_markdown"], BOOK)
        dist = {x["band"]: x["counts"] for x in d["distance"]}
        self.assertEqual(dist["〜1600"], [1, 0, 0, 2])
        self.assertEqual(dist["1800〜"], [0, 1, 0, 0])                            # 資料のあとの走が点の表に入る
        self.assertEqual({x["band"]: x["n"] for x in d["book_only"]["distance"]}["1800〜"], 0)
        self.assertEqual({x["group"]: x["roi_win"] for x in d["popularity"]}["5人気〜"], 4.5)   # 900円÷2走
        self.assertEqual([x["label"] for x in d["class_by_sex"]], ["新馬", "未勝利"])
        self.assertEqual(d["best_courses"], {"牡": ["東京芝1600"]})               # 誌面だけの表はそのまま
        self.assertTrue(d["scoring_basis"].startswith("追記：通算"))
        base = ib.parse(BOOK, "テスト")
        self.assertEqual(base["distance"], d["book_only"]["distance"])
        self.assertNotIn("book_only", base)

    def test_total_only_for_sex_split_books(self):
        book = "# 旧形式\n## 距離別成績\n| 路面 | 距離 | 着度数 | 複勝率 |\n|---|---|---|---|\n| 芝 | 2500〜 | 2-1-1／10 | 40.0% |\n"
        with self.assertRaises(ValueError):
            ib.parse(book + "\n" + bs.HEAD_TOTAL + "\n\n### 距離別成績\n", "テスト")


class PoolUsesBookNumbers(unittest.TestCase):
    def test_other_sires_average_ignores_total(self):
        """他の父の平均（pool_rel）は、通算の追記がある父も誌面の数で入れる＝通算を足しても他の父の比は動かない。"""
        import stallionbook as sb
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with_total, book_only = Path(tmp.name) / "a", Path(tmp.name) / "b"
        with_total.mkdir()
        book_only.mkdir()
        n_total = 0
        for f in sorted((ROOT / "data/stallions").glob("*.json")):
            d = json.loads(f.read_text(encoding="utf-8"))
            (with_total / f.name).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            if d.get("book_only"):
                n_total += 1
                d = dict(d, **d.pop("book_only"))
                d.pop("scoring_basis", None)
            (book_only / f.name).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        if not n_total:
            self.skipTest("通算の追記がある父がまだない")
        pools = []
        for folder in (with_total, book_only):
            with patch.object(sb, "DIR", str(folder)), patch.object(sb, "_DB", None), patch.dict(sb._POOL, clear=True):
                pools.append({(s, k): sb.pool_rel("distance", s, k) for s in ("芝", "ダート")
                              for k in range(1000, 3700, 100)})
        self.assertEqual(pools[0], pools[1])


if __name__ == "__main__":
    unittest.main()
