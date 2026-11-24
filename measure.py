"""
家具の写真から、転倒防止策（L字金具・突っ張り棒など）の有無と種類を Gemini に判定させる

判定の強さ（level）と、地震の判定（judge.py）での扱い:
  strong（倒れない）   : 壁に固定する対策（L字金具・ベルト・チェーン）が正しく付いている、
                         または突っ張り棒と、ストッパーか粘着マットの組み合わせ
                         → 倒れないものとして扱う（倒れる範囲なし）
  weak（倒れにくい）   : 突っ張り棒・ストッパー・粘着マット・上下の連結のどれか1つだけ、
                         または固定する対策でも取り付けに気になる点がある
                         → 倒れる範囲を高さの半分に短くする（傾いて止まる・ずれる程度を想定）
  none（対策なし）     : 転倒防止策が写っていない。耐震ラッチは扉の開き防止で、家具の転倒は防がないので none
"""

import json

from PIL import Image

KINDS = ["L字金具", "突っ張り棒", "粘着マット", "ストッパー", "ベルト", "チェーン", "上下の連結", "耐震ラッチ"]
WALL_FIX = {"L字金具", "ベルト", "チェーン"}
SUPPORT = {"突っ張り棒", "粘着マット", "ストッパー", "上下の連結"}
LEVEL_JA = {"strong": "固定済み（倒れにくい）", "weak": "一部対策済み", "none": "対策なし"}

PROMPT = """\
あなたは住まいの地震対策（家具の転倒防止）の専門家です。
添付の写真（{n}枚）は、利用者が「{name}」の転倒防止策を確認するために撮ったものです。
写真から、転倒防止策の有無と種類、取り付けの状態を判定してください。

対策の種類は次のどれかで答えてください:
- L字金具: 家具と壁をネジで固定する金具
- 突っ張り棒: 家具の天板と天井の間に立てるポール式の器具
- 粘着マット: 家具の底に貼るジェル状・粘着式のマット
- ストッパー: 家具の前側の下に差し込む、くさび形・板状の器具
- ベルト: 家具と壁（または柱）をつなぐベルト式の器具
- チェーン: 家具と壁をつなぐ鎖・ワイヤー
- 上下の連結: 上下に分かれた家具（食器棚など）をつなぐ金具
- 耐震ラッチ: 扉が地震で開かないようにする留め具

出力は次の形式の JSON のみ:
{{
  "is_target": "yes" | "no" | "unknown",
  "seen_furniture": "写真に写っている家具（分からなければ空文字）",
  "measures": [
    {{"type": "上の種類のどれか", "status": "ok" | "concern" | "unknown", "note": "取り付けの状態・気になる点", "where": "写真のどこに写っているか"}}
  ],
  "no_measure_visible": true | false,
  "confidence": 0.0〜1.0,
  "reason": "判断の根拠（写真のどこを見たか）を1〜3文で"
}}

守ること:
- 写真が「{name}」のものか分からない場合は is_target を "unknown"、明らかに別の物なら "no" にする
- 対策が写っていない・見えない場合は measures を空にし、no_measure_visible を true にする。推測で対策を書かない
- status は、正しく付いているように見えれば "ok"、緩み・すき間・ネジが見えない・天井側が浮いている等があれば "concern"、
  写真から判断できなければ "unknown"
- 写真に写っていない部分（壁の中の下地など）は、分からないとして扱い、断定しない
"""


def level_of(analysis: dict) -> str:
    """Gemini の判定から、地震の判定での扱い（strong / weak / none）を決める"""
    if analysis.get("is_target") == "no":
        return "none"
    ms = [m for m in analysis.get("measures") or [] if m.get("type") in KINDS and m.get("type") != "耐震ラッチ"]
    ok = {m["type"] for m in ms if m.get("status") == "ok"}
    any_ = {m["type"] for m in ms}
    if ok & WALL_FIX:
        return "strong"
    if "突っ張り棒" in ok and ok & {"粘着マット", "ストッパー"}:
        return "strong"
    if any_ & (WALL_FIX | SUPPORT):
        return "weak"
    return "none"


def analyze(photo_paths: list, name: str, models=None) -> tuple[dict, str]:
    """写真を Gemini に渡して判定する。(判定 JSON, 使ったモデル) を返す"""
    import mimetypes

    from google.genai import types

    from gemini_util import generate

    parts = []
    for p in photo_paths:
        mime = mimetypes.guess_type(str(p))[0] or "image/jpeg"
        parts.append(types.Part.from_bytes(data=_shrink(p), mime_type="image/jpeg" if mime != "image/png" else mime))
    parts.append(PROMPT.format(n=len(photo_paths), name=name))
    response, used = generate(parts, models=models, response_mime_type="application/json")
    data = json.loads(response.text)
    if isinstance(data, list):
        data = data[0] if data else {}
    return normalize(data), used


def normalize(d: dict) -> dict:
    ms = []
    for m in d.get("measures") or []:
        if not isinstance(m, dict):
            continue
        t = m.get("type")
        if t not in KINDS:
            continue
        ms.append({"type": t, "status": m.get("status") if m.get("status") in ("ok", "concern", "unknown") else "unknown",
                   "note": str(m.get("note") or ""), "where": str(m.get("where") or "")})
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence", 0))))
    except (TypeError, ValueError):
        conf = 0.0
    out = {"is_target": d.get("is_target") if d.get("is_target") in ("yes", "no", "unknown") else "unknown",
           "seen_furniture": str(d.get("seen_furniture") or ""), "measures": ms,
           "no_measure_visible": bool(d.get("no_measure_visible")) or not ms, "confidence": round(conf, 2),
           "reason": str(d.get("reason") or "")}
    out["level"] = level_of(out)
    return out


def _shrink(path, max_side=1600) -> bytes:
    """大きな写真は縮めてから送る（通信量と処理時間を減らす）"""
    import io
    from PIL import ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")  # スマホの写真は向きを EXIF で持つ（縮めると消えて横倒しになる）
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        return buf.getvalue()


# 写真が届くまでの確認用：家具の名前に応じた仮の判定（Gemini は使わない）
MOCK = {
    "冷蔵庫": {"is_target": "yes", "seen_furniture": "冷蔵庫", "measures": [
        {"type": "ベルト", "status": "ok", "note": "冷蔵庫の上部の背面と壁が、2本のベルトでつながっている", "where": "写真の上部、冷蔵庫の背面と壁の間"}],
        "confidence": 0.82, "reason": "冷蔵庫の上部から壁に向かってベルトが張られ、たるみがないように見える。"},
    "本棚": {"is_target": "yes", "seen_furniture": "本棚", "measures": [
        {"type": "突っ張り棒", "status": "concern", "note": "天井側の受け板が少し浮いて見える", "where": "写真の上部、天板と天井の間"}],
        "confidence": 0.64, "reason": "天板と天井の間にポールが2本見えるが、片方の受け板が天井から離れて見える。"},
    "食器棚": {"is_target": "yes", "seen_furniture": "食器棚", "measures": [
        {"type": "突っ張り棒", "status": "ok", "note": "左右に1本ずつ、天井まで届いている", "where": "写真の上部"},
        {"type": "ストッパー", "status": "ok", "note": "前側の下に、くさび形のストッパーが入っている", "where": "写真の下部、扉の下"},
        {"type": "耐震ラッチ", "status": "ok", "note": "上段の扉の内側にラッチが見える", "where": "写真の中央、上段の扉"}],
        "confidence": 0.77, "reason": "天井側のポールと、床側のストッパーの両方が写っている。"},
}


def mock(name: str) -> dict:
    base = next((v for k, v in MOCK.items() if k in name), None) or {
        "is_target": "unknown", "seen_furniture": "", "measures": [], "confidence": 0.3,
        "reason": "（仮の判定）この家具の仮データはないため、対策なしとして扱います。"}
    return normalize(base)
