"""JRA公式のコース内外の矢印と、障害の芝からダートへの矢印を区別する。"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jra


def read_race(detail, category, *, year=2022, day=1):
    # 2021、22年天皇賞春の保存HTMLと同じセル構造。単独ページには全日版のrace_result_11Rを補う。
    data = f"""
    <div class="race_result_unit" id="race_result_11R">
      <div class="cell date">{year}年5月{day}日（日曜） 2回阪神12日</div>
      <div class="cell category">{category}</div>
      <div class="cell course">
        <span class="cap">コース：</span>3,200<span class="unit">メートル</span><span class="detail">（{detail}）</span></div>
      <tbody></tbody>
    </div>"""
    race, = jra.parse_day(data)
    return race


class CourseKind(unittest.TestCase):
    def test_hanshin_tenno_spring_stays_flat(self):
        for year, day in ((2021, 2), (2022, 1)):
            with self.subTest(year=year):
                r = read_race("芝・右 外&rarr;内", "4歳以上", year=year, day=day)
                self.assertEqual((r["race_id"], r["surface"], r["distance"], r["turn"]),
                                 (f"{year}09021211", "芝", 3200, "右"))
                self.assertEqual(r["course_detail"], "芝・右 外→内")

    def test_obstacle_with_and_without_transition(self):
        for course in ("芝", "芝 外内", "芝 内外", "芝→ダート"):
            with self.subTest(course=course):
                self.assertEqual(read_race(course, "障害3歳以上")["surface"], "障害")
        # 種別のセルを欠いたページでも、芝からダートへ移る障害の表記を保持する。
        self.assertEqual(read_race("芝&rarr;ダート", "")["surface"], "障害")

    def test_standard_surfaces(self):
        self.assertEqual(read_race("芝・右 外", "3歳以上")["surface"], "芝")
        self.assertEqual(read_race("ダート・左", "3歳以上")["surface"], "ダート")


if __name__ == "__main__":
    unittest.main()
