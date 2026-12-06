"""本番予想から分離した学習候補。発走前の比較記録用で、印・EVを変更しない。"""
import hashlib
import json
import math
from pathlib import Path

import empirical_model as raw
import prediction

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "data/models/raw-form-v1.json"


def forecast(horses, context, market, *, artifact=ARTIFACT):
    meta = {"method": raw.VERSION, "label": "生近走の学習候補", "ready": False,
            "status": "research_only", "approved_for_live": False,
            "independent_edge_validated": False, "predictions": {},
            "note": "本番未採用。発走前保存で市場基準と比較する候補です"}
    path = Path(artifact)
    if not path.exists():
        return dict(meta, reason="学習候補のモデルなし")
    try:
        content = path.read_bytes()
        model = json.loads(content)
        meta.update(model_sha256=hashlib.sha256(content).hexdigest(),
                    train_through=model["train_through"], train_races=model["train_races"],
                    validation_status=model.get("validation_status", "research_only"),
                    diagnostic_gate=model.get("diagnostic_gate"))
        expected = hashlib.sha256((ROOT / "scripts/empirical_model.py").read_bytes()).hexdigest()
        if model.get("code_sha256") != expected or model.get("feature_code_sha256") != raw.feature_manifest():
            raise ValueError("モデルと特徴計算のコード版が異なる")
        if (model.get("features") != list(raw.FEATURES) or len(model.get("beta", [])) != len(raw.FEATURES)
                or len(model.get("scales", [])) != len(raw.FEATURES) or not model.get("converged")
                or any(not raw.number(x) for x in model["beta"])
                or any(not raw.number(x) or x <= 0 for x in model["scales"])):
            raise ValueError("学習モデルが不完全または未収束")
        if context["date"] <= model["train_through"]:
            raise ValueError("学習期間内のレースには予測を出さない")
        if context.get("surface") not in ("芝", "ダート") or context.get("venue") == "新潟":
            raise ValueError("対象条件外")
        if not isinstance(horses, (list, tuple)) or any(not isinstance(h, dict) for h in horses):
            raise ValueError("出走馬の入力が不正")
        ids = [h.get("horse_id") for h in horses]
        if (not ids or any(not isinstance(hid, str) or not hid for hid in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("馬IDが欠落または重複")
        entered = [h for h in horses if prediction.active(h)]
        keys = [h.get("key") or h.get("horse_id") for h in entered]
        if (not prediction.states_known(horses) or not keys or not all(keys)
                or any(not isinstance(key, str) for key in keys)
                or len(set(keys)) != len(keys) or not isinstance(market, dict)
                or set(market) != set(keys) or any(not isinstance(market[key], dict) for key in keys)):
            raise ValueError("全出走馬の市場確率・出走状態が必要")
        prior = [market[key].get("p_win") for key in keys]
        if (any(not raw.number(p) or not 0 < p <= 1 for p in prior)
                or abs(math.fsum(prior) - 1) > 1e-9):
            raise ValueError("全出走馬の市場確率が不正。欠測を再正規化せず保留")
        race = {"date": context["date"], "horses": [
            {"x": raw.features(h, context), "p": p}
            for h, p in zip(entered, prior)]}
        q = raw.predict(race, model)
        meta["predictions"] = {key: {"horse_id": h["horse_id"], "p_win": p}
                               for h, key, p in zip(entered, keys, q)}
        meta.update(ready=True, reason="市場基準を上回る精度の採用条件を満たしていません。本番未採用")
    except (ValueError, KeyError, TypeError, OSError) as error:
        meta.update(ready=False, predictions={}, reason=str(error))
    return meta
