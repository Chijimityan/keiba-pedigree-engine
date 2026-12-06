"""コースの形状。種牡馬辞典 P.7 のサドラー系の条件などに使う。

出典: JRA のコース仕様（直線長・高低差）。起伏の大小はここから決める。
サドラー系は「コースに起伏があり、タイムも遅めの競馬」で強い、とあるので
高低差を持っておく必要がある。
"""
# 芝コースの直線長(m)と高低差(m)。JRA公表値。
TURF = {
    "札幌": {"straight": 266, "updown": 0.7, "flat": True},
    "函館": {"straight": 262, "updown": 3.5, "flat": False},
    "福島": {"straight": 292, "updown": 1.9, "flat": True},
    "新潟": {"straight": 359, "updown": 0.8, "flat": True},      # 外回り658m
    "東京": {"straight": 526, "updown": 2.7, "flat": False},
    "中山": {"straight": 310, "updown": 5.3, "flat": False},     # JRA最大の高低差
    "中京": {"straight": 413, "updown": 3.5, "flat": False},
    "京都": {"straight": 404, "updown": 4.3, "flat": False},     # 外回り。内回りは3.1
    "阪神": {"straight": 473, "updown": 2.4, "flat": False},     # 外回り。内回りは1.9
    "小倉": {"straight": 293, "updown": 3.0, "flat": True},
}
# 直線だけのコース（新潟芝1000m）
STRAIGHT_ONLY = {("新潟", "芝", 1000)}


def info(venue, surface="芝"):
    return TURF.get(venue) or {}


def is_straight_course(venue, surface, distance):
    return (venue, surface, distance) in STRAIGHT_ONLY


def updown(venue):
    return (TURF.get(venue) or {}).get("updown")


def is_undulating(venue, threshold=3.0):
    """起伏のあるコースか。中山5.3/京都4.3/中京3.5/函館3.5 が該当"""
    u = updown(venue)
    return (u is not None) and u >= threshold
