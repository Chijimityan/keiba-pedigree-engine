#!/usr/bin/env python3
"""海外の種牡馬の産駒資料（sources/stallions_overseas/*.md）を、父の netkeiba ID で引く。表示だけ。

2026-11-28 ユーザー「海外のデータ使っていいからゴリアット 父 AdlerflugなどのMD作ってみて」「別に海外もOKです」。
作り方は debug/2026-11-28/foreign-sires/REPORT.md（TRC の重賞の全出走と netkeiba の産駒の全走から）。
点・印・消し・買い目には使わない：数字の多くは日本に来る馬自身の海外の走で、それは力の点（abroad_rating）に
もう入っている（二重に数える）うえ、重賞の頭数からの見込み比は JRA の資料の目安と物差しが違う。
data/stallions（資料の目安・前向き記録の版）には入れない。
"""
import glob
import os
import re

BASE = os.path.expanduser("~/keiba")
DIR = os.path.join(BASE, "sources", "stallions_overseas")
_DB = None


def _parse(path):
    with open(path, encoding="utf-8") as source:
        md = source.read()
    m = re.search(r"netkeiba種牡馬ID\s*([0-9a-z]{10})", md)
    if not m:
        return None
    title = re.match(r"#\s*(.+?)産駒傾向", md)
    points, inside = [], False
    for line in md.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## 要点"
            continue
        if inside and line.startswith("- "):
            points.append(line[2:].strip())
    ids = [m[1]]
    lab = re.search(r"^競馬ラボ種牡馬ID\s*([0-9]{8})\s*$", md, re.M)
    if lab:
        ids.append(f"keibalab:breed:{lab[1]}")
    return ids, {"name": title.group(1).strip() if title else os.path.basename(path)[:-3],
                        "file": os.path.relpath(path, BASE), "points": points, "markdown": md}


def _load():
    global _DB
    if _DB is None:
        _DB = {}
        for f in sorted(glob.glob(os.path.join(DIR, "*.md"))):
            r = _parse(f)
            if r:
                ids, book = r
                for sire_id in ids:
                    _DB[sire_id] = book
    return _DB


def lookup(sire_id):
    """父の netkeiba ID → {"name","file","points","markdown"}。なければ None"""
    return _load().get(str(sire_id or "")) or None
