"""
火災への備え（設備・防災用品）：消火器・住宅用火災警報器のラベルを写真から読み取る（Gemini）と、期限の判定

読み取る項目:
  消火器           : 製造年、使用期限（ラベルに「使用期限」「〇〇年まで」などの印字がある場合）
  住宅用火災警報器 : 製造年（本体の側面・裏のラベル）。交換の目安は製造から10年
読めない項目は推測せず「不明」とする（使用期限を製造年から計算しない）
"""

import datetime as dt
import json
import re

KEYS_JA = {"extinguisher": "消火器", "alarm": "住宅用火災警報器"}
ALARM_LIFE_YEARS = 10      # 住宅用火災警報器の交換の目安（製造から10年）
EXT_NEAR_DAYS = 365        # 消火器の使用期限が「期限間近」とみなす残り日数

PROMPT = """\
あなたは住宅の防火設備の点検員です。
添付の写真（{n}枚）は、利用者が「{name}」の本体のラベルを確認するために撮ったものです。
ラベルの印字から、製造年と使用期限を読み取ってください。

出力は次の形式の JSON のみ:
{{
  "is_target": "yes" | "no" | "unknown",
  "seen": "写真に写っている物（分からなければ空文字）",
  "made_year": 西暦の数字 または null,
  "made_text": "製造年の印字をそのまま（なければ空文字）",
  "expiry": "YYYY" | "YYYY-MM" | "不明",
  "expiry_text": "使用期限・交換時期の印字をそのまま（なければ空文字）",
  "confidence": 0.0〜1.0,
  "note": "読み取りで気になった点（印字がかすれている、ラベルが写っていない等）を1文で"
}}

守ること:
- 写真が「{name}」でない、または分からない場合は is_target を "no" / "unknown" にする
- 印字が写っていない・読めない項目は、made_year を null、expiry を "不明" にする。推測で書かない
- 使用期限を製造年から計算しない。ラベルに期限・交換時期の印字があるときだけ expiry に書く
- 和暦（令和・平成）の印字は西暦に直す（令和1年=2019年、平成31年=2019年）。直した場合は note に書く
"""


def normalize(d: dict) -> dict:
    d = d if isinstance(d, dict) else {}
    try:
        year = int(d.get("made_year")) if d.get("made_year") not in (None, "") else None
    except (TypeError, ValueError):
        year = None
    if year is not None and not 1980 <= year <= dt.date.today().year + 1:
        year = None
    expiry = str(d.get("expiry") or "不明")
    if not re.fullmatch(r"\d{4}(-\d{2})?", expiry):
        expiry = "不明"
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence") or 0)))
    except (TypeError, ValueError):
        conf = 0.0
    return {
        "is_target": d.get("is_target") if d.get("is_target") in ("yes", "no", "unknown") else "unknown",
        "seen": str(d.get("seen") or ""), "made_year": year, "made_text": str(d.get("made_text") or ""),
        "expiry": expiry, "expiry_text": str(d.get("expiry_text") or ""),
        "confidence": conf, "note": str(d.get("note") or ""),
    }


def analyze(photo_paths: list, key: str, models=None) -> tuple[dict, str]:
    from google.genai import types

    from gemini_util import generate
    from measure import _shrink

    name = KEYS_JA.get(key, key)
    parts = [types.Part.from_bytes(data=_shrink(p), mime_type="image/jpeg") for p in photo_paths]
    parts.append(PROMPT.format(n=len(photo_paths), name=name))
    response, used = generate(parts, models=models, response_mime_type="application/json")
    return normalize(json.loads(response.text)), used


# 写真が届くまでの確認用（Gemini は使わない）
MOCK = {
    "extinguisher": {"is_target": "yes", "seen": "住宅用消火器", "made_year": 2017, "made_text": "2017年製",
                     "expiry": "2027-06", "expiry_text": "使用期限 2027年6月", "confidence": 0.8,
                     "note": "（仮の読み取り）本体の側面のラベルに製造年と使用期限がある想定です。"},
    "alarm": {"is_target": "yes", "seen": "住宅用火災警報器（煙式）", "made_year": 2015, "made_text": "2015年製",
              "expiry": "不明", "expiry_text": "", "confidence": 0.75,
              "note": "（仮の読み取り）本体の裏のラベルに製造年がある想定です。交換時期の印字は写っていません。"},
}


def mock(key: str) -> dict:
    return normalize(MOCK.get(key) or {"note": "（仮の読み取り）この物の仮データはありません。"})


# ---------- 期限の判定（judge.py・助言で使う） ----------

def expiry_date(s: str | None):
    """YYYY は年末、YYYY-MM は月末"""
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", s)
    if not m:
        return None
    y, mo = int(m[1]), int(m[2] or 12)
    nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def extinguisher_status(label: dict | None, today=None) -> dict:
    today = today or dt.date.today()
    label = label or {}
    d = expiry_date(label.get("expiry"))
    out = {"製造年": label.get("made_year"), "使用期限": label.get("expiry") or "不明"}
    if not d:
        out["期限の状態"] = "不明（ラベルの使用期限を確認してください）"
    else:
        days = (d - today).days
        out["期限の状態"] = "期限切れ" if days < 0 else "期限間近（1年以内）" if days <= EXT_NEAR_DAYS else "期限内"
        out["期限までの日数"] = days
    return out


def alarm_status(label: dict | None, today=None) -> dict:
    today = today or dt.date.today()
    y = (label or {}).get("made_year")
    out = {"製造年": y}
    if not y:
        out["交換の目安"] = "不明（本体のラベルの製造年を確認してください）"
    else:
        age = today.year - y
        out["製造からの年数"] = age
        out["交換の目安"] = (f"製造から{ALARM_LIFE_YEARS}年を過ぎています（交換の目安）" if age >= ALARM_LIFE_YEARS
                         else f"まもなく{ALARM_LIFE_YEARS}年です（交換の準備を）" if age == ALARM_LIFE_YEARS - 1
                         else f"製造から{ALARM_LIFE_YEARS}年以内")
    return out
