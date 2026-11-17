"""
備蓄品の写真から、品名・種類・数量・期限を Gemini に読み取らせる

1枚に複数の品が写っていれば品ごとに返す。期限が写っていない・読めない場合は推測せず「不明」。
日数の計算（水は1人1日3L、食料は1人1日3食）は画面側（app.js）で行う。
"""

import json
import re

CATEGORIES = ["水", "主食", "おかず", "ミルク", "薬", "電池", "明かり", "衛生用品", "乳幼児用品", "介護用品", "ペットフード", "ペット用品", "その他"]

PROMPT = """\
あなたは家庭の防災備蓄の整理を手伝うアシスタントです。
添付の写真（{n}枚）は、利用者が「{spot}」の置き場所にある備蓄品を撮ったものです。
写っている備蓄品を品ごとに読み取ってください。

出力は次の形式の JSON のみ:
{{
  "items": [
    {{
      "name": "品名（パッケージの表記。例: 保存水 2L、アルファ米 白飯）",
      "category": "水" | "主食" | "おかず" | "ミルク" | "薬" | "電池" | "明かり" | "衛生用品" | "乳幼児用品" | "介護用品" | "ペットフード" | "ペット用品" | "その他",
      "count": 個数・本数（整数。数えられなければ見えている数）,
      "unit": "本" | "個" | "袋" | "缶" | "箱" | "パック" など,
      "volume_l": 1つあたりの容量（リットル。水・飲み物だけ。それ以外は null）,
      "meals": 1つあたりで何食分になるかの目安（主食・おかず・ミルク。分からなければ 1。それ以外は null）,
      "expiry": "YYYY-MM-DD" | "YYYY-MM" | "不明",
      "expiry_text": "写真に写っている期限の表記そのまま（なければ空文字）",
      "confidence": 0.0〜1.0
    }}
  ],
  "note": "読み取りで気になったこと（箱の中身が見えない、ラベルが読めない など）"
}}

守ること:
- 1枚に複数の品が写っていれば、品ごとに分けて返す。同じ品が複数あれば count にまとめる
- 賞味期限・使用期限が写っていない、または読めない場合は、推測せず expiry を "不明" にする
- 個数が箱で隠れて数えられない場合は、見えている数を count にし、note にその旨を書く
- 写っていない品を作らない。備蓄品が写っていなければ items を空にする
"""


def normalize(d: dict) -> dict:
    items = []
    for it in (d.get("items") if isinstance(d, dict) else d) or []:
        if not isinstance(it, dict) or not it.get("name"):
            continue
        cat = it.get("category") if it.get("category") in CATEGORIES else "その他"
        try:
            count = max(0, int(round(float(it.get("count") or 1))))
        except (TypeError, ValueError):
            count = 1
        def num(v):
            try:
                return round(float(v), 2) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None
        expiry = str(it.get("expiry") or "不明").strip()
        if not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", expiry):
            expiry = "不明"
        items.append({
            "name": str(it["name"]), "category": cat, "count": count, "unit": str(it.get("unit") or "個"),
            "volume_l": num(it.get("volume_l")) if cat == "水" else None,
            "meals": (num(it.get("meals")) or 1) if cat in ("主食", "おかず", "ミルク") else None,
            "expiry": expiry, "expiry_text": str(it.get("expiry_text") or ""),
            "confidence": max(0.0, min(1.0, num(it.get("confidence")) or 0.0)),
        })
    return {"items": items, "note": str(d.get("note") or "") if isinstance(d, dict) else ""}


def analyze(photo_paths: list, spot: str, models=None) -> tuple[dict, str]:
    from google.genai import types

    from gemini_util import generate
    from measure import _shrink

    parts = [types.Part.from_bytes(data=_shrink(p), mime_type="image/jpeg") for p in photo_paths]
    parts.append(PROMPT.format(n=len(photo_paths), spot=spot))
    response, used = generate(parts, models=models, response_mime_type="application/json")
    return normalize(json.loads(response.text)), used


# 写真が届くまでの確認用：置き場所の名前に応じた仮の読み取り結果（Gemini は使わない）
MOCK = {
    "水": {"items": [
        {"name": "保存水 2L", "category": "水", "count": 6, "unit": "本", "volume_l": 2, "expiry": "2031-03", "expiry_text": "2031.03", "confidence": 0.9}],
        "note": "（仮の読み取り）箱の側面に期限の印字がある想定です。"},
    "非常食": {"items": [
        {"name": "アルファ米 白飯", "category": "主食", "count": 6, "unit": "袋", "meals": 1, "expiry": "2030-08", "expiry_text": "2030.8", "confidence": 0.85},
        {"name": "缶入りパン", "category": "主食", "count": 3, "unit": "缶", "meals": 1, "expiry": "2026-12-05", "expiry_text": "2026.12.05", "confidence": 0.8},
        {"name": "レトルトカレー", "category": "おかず", "count": 4, "unit": "個", "meals": 1, "expiry": "2026-10", "expiry_text": "2026.10", "confidence": 0.75},
        {"name": "さば缶", "category": "おかず", "count": 2, "unit": "缶", "meals": 1, "expiry": "不明", "expiry_text": "", "confidence": 0.6}],
        "note": "（仮の読み取り）さば缶は底の印字が写っていないため、期限は不明としました。"},
    "懐中電灯": {"items": [
        {"name": "LED 懐中電灯", "category": "明かり", "count": 1, "unit": "個", "expiry": "不明", "expiry_text": "", "confidence": 0.9},
        {"name": "単3形 乾電池", "category": "電池", "count": 4, "unit": "本", "expiry": "2033-05", "expiry_text": "2033-05", "confidence": 0.8},
        {"name": "保存水 2L", "category": "水", "count": 2, "unit": "本", "volume_l": 2, "expiry": "2030-11", "expiry_text": "2030.11", "confidence": 0.85}],
        "note": "（仮の読み取り）枕元の袋の中身を写した想定です。"},
    "持ち出し袋": {"items": [
        {"name": "保存水 500mL", "category": "水", "count": 3, "unit": "本", "volume_l": 0.5, "expiry": "2030-04", "expiry_text": "2030.04", "confidence": 0.85},
        {"name": "乾パン", "category": "主食", "count": 2, "unit": "缶", "meals": 1, "expiry": "2029-09", "expiry_text": "2029.9", "confidence": 0.8},
        {"name": "携帯ラジオ", "category": "その他", "count": 1, "unit": "個", "expiry": "不明", "expiry_text": "", "confidence": 0.7},
        {"name": "常備薬", "category": "薬", "count": 1, "unit": "袋", "expiry": "不明", "expiry_text": "", "confidence": 0.5}],
        "note": "（仮の読み取り）玄関の非常持ち出し袋の中身を広げて写した想定です。薬の期限は写っていないため不明としました。"},
}


def mock(spot: str) -> dict:
    base = next((v for k, v in MOCK.items() if k in spot), None) or {"items": [], "note": "（仮の読み取り）この置き場所の仮データはありません。"}
    return normalize(base)
