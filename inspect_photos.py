"""
定期点検：前回と今回の写真を Gemini に比べさせ、変わった所を指摘させる

- 家具（kind="furniture"）: 固定具が外れた・ゆるんだ、家具の位置や向きが変わった、対策が増えた など
- 備蓄品（kind="stock"）: 量が減った・増えた、品が入れ替わった、期限切れの品がある など
写真が同じ場所を写していない・比べられない場合は、推測せずそう答えさせる。
"""

import json

CHANGE_TYPES = {
    "furniture": ["固定具が外れている", "固定具がゆるんでいる", "家具の位置が変わった", "家具の向きが変わった",
                  "新しい対策が増えた", "家具の上に物が増えた", "その他"],
    "stock": ["備蓄が減っている", "備蓄が増えた", "品が入れ替わった", "期限切れの品がある", "置き場所が変わった", "その他"],
}

PROMPT = """\
あなたは住まいの防災点検を手伝う専門家です。
同じ「{name}」を、前回の点検（最初の {nb} 枚）と今回の点検（後の {na} 枚）で撮った写真を比べてください。
{focus}

変化の種類は次のどれかで答えてください: {types}

出力は次の形式の JSON のみ:
{{
  "comparable": true | false,
  "changes": [
    {{"type": "上の種類のどれか", "severity": "high" | "mid" | "low", "detail": "何がどう変わったか（写真のどこを見たか）"}}
  ],
  "summary": "点検の結果を1〜2文で",
  "confidence": 0.0〜1.0
}}

守ること:
- 前回と今回で同じ物・同じ場所を写していないなど、比べられない場合は comparable を false にし、changes を空にする
- 写真から分からないことは推測しない。変化が見つからなければ changes を空にし、summary に「大きな変化は見当たりません」と書く
- severity は、地震のときの危険が増す変化（固定具が外れた、備蓄が大きく減った など）を high にする
"""

FOCUS = {
    "furniture": "家具の転倒防止策（L字金具・突っ張り棒・粘着マット・ストッパー・ベルト・チェーン・上下の連結）が、"
                 "外れていないか・ゆるんでいないか、家具の位置や向きが変わっていないかを見てください。",
    "stock": "備蓄品（水・食料・電池・薬など）の数が減っていないか、品が入れ替わっていないか、期限の表示を見てください。",
}


def normalize(d: dict, kind: str) -> dict:
    types = CHANGE_TYPES.get(kind, CHANGE_TYPES["furniture"])
    ch = []
    for c in d.get("changes") or []:
        if not isinstance(c, dict):
            continue
        ch.append({"type": c.get("type") if c.get("type") in types else "その他",
                   "severity": c.get("severity") if c.get("severity") in ("high", "mid", "low") else "mid",
                   "detail": str(c.get("detail") or "")})
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence", 0))))
    except (TypeError, ValueError):
        conf = 0.0
    return {"comparable": bool(d.get("comparable", True)), "changes": ch,
            "summary": str(d.get("summary") or ""), "confidence": round(conf, 2)}


def compare(kind: str, name: str, before: list, after: list, models=None) -> tuple[dict, str]:
    from google.genai import types

    from gemini_util import generate
    from measure import _shrink

    parts = [types.Part.from_bytes(data=_shrink(p), mime_type="image/jpeg") for p in [*before, *after]]
    parts.append(PROMPT.format(name=name, nb=len(before), na=len(after), focus=FOCUS.get(kind, ""),
                               types="、".join(CHANGE_TYPES.get(kind, CHANGE_TYPES["furniture"]))))
    response, used = generate(parts, models=models, response_mime_type="application/json")
    data = json.loads(response.text)
    if isinstance(data, list):
        data = data[0] if data else {}
    return normalize(data, kind), used


# 写真が届くまでの確認用：仮の指摘（Gemini は使わない）
MOCK = {
    ("furniture", "冷蔵庫"): {"comparable": True, "changes": [
        {"type": "固定具がゆるんでいる", "severity": "high", "detail": "右側のベルトがたるんでいる。前回はまっすぐ張っていた（写真の上部）"}],
        "summary": "ベルトの1本がゆるんでいます。締め直してください。", "confidence": 0.78},
    ("furniture", "本棚"): {"comparable": True, "changes": [
        {"type": "家具の位置が変わった", "severity": "mid", "detail": "本棚が前回より壁から離れ、すき間が広がっている（写真の左端）"},
        {"type": "家具の上に物が増えた", "severity": "low", "detail": "天板の上に箱が2つ置かれている"}],
        "summary": "本棚が壁から少し離れ、上に物が増えています。", "confidence": 0.7},
    ("stock", "水"): {"comparable": True, "changes": [
        {"type": "備蓄が減っている", "severity": "high", "detail": "2L のボトルが前回 6本 → 今回 4本"}],
        "summary": "水が 2本減っています。買い足してください。", "confidence": 0.85},
    ("stock", "非常食"): {"comparable": True, "changes": [
        {"type": "期限切れの品がある", "severity": "mid", "detail": "レトルトカレーの箱の期限が 2026.10 で切れている"}],
        "summary": "期限切れの品があります。入れ替えてください。", "confidence": 0.72},
}


def mock(kind: str, name: str) -> dict:
    base = next((v for (k, n), v in MOCK.items() if k == kind and n in name), None) or {
        "comparable": True, "changes": [], "summary": "（仮の指摘）大きな変化は見当たりません。", "confidence": 0.6}
    return normalize(base, kind)
