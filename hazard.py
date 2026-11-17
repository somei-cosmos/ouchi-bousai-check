"""
家の場所のハザード情報を取得する（F）

外部に送るのは次だけ（住所・緯度経度そのものは送らない）:
- J-SHIS（防災科研）: 250m メッシュコード … 今後30年に震度6弱・6強以上の揺れに見舞われる確率、表層地盤の増幅率
- 重ねるハザードマップ（国土交通省・国土地理院）: ズーム17のタイル番号 … 洪水（想定最大規模）の浸水深、浸水継続時間、
  津波・高潮の浸水深、土砂災害警戒区域（土石流・急傾斜地の崩壊・地すべり）
タイルの色は、公式の凡例画像（disaportal.gsi.go.jp/hazardmap/copyright/img/*.png）から読み取った色と完全一致で照合する。
照合できない色は「判定できない」とし、推測で区分を当てはめない。

状態（status）:
  in       … 想定区域内（class に区分）
  out      … 想定区域外（タイルがない、またはその地点に色がない）。ただし「安全とは限らない」
  unknown  … 色が凡例と一致しない（判定できない）
  error    … 取得できない（通信できない・上限超過など）
"""

import io
import json
import math
import time
import urllib.error
import urllib.request
from collections import Counter

from PIL import Image

UA = {"User-Agent": "ouchi-bousai-check/1.0 (local app)"}
ZOOM = 17
JSHIS_VERSION = "Y2024"

# ---------- 凡例（公式の凡例画像から読み取った色） ----------
# 浸水深（洪水・津波・高潮で共通：shinsui_legend3.png）
DEPTH = {
    "ffffb3": ("0-0.3", "0.3m未満", 0.3), "f7f5a9": ("0-0.5", "0.5m未満", 0.5),
    "f8e1a6": ("0.5-1", "0.5〜1m", 1.0), "ffd8c0": ("0.5-3", "0.5〜3m", 3.0),
    "ffb7b7": ("3-5", "3〜5m", 5.0), "ff9191": ("5-10", "5〜10m", 10.0),
    "f285c9": ("10-20", "10〜20m", 20.0), "dc7adc": ("20-", "20m以上", 99.0),
}
# 浸水継続時間（shinsui_legend_l2_keizoku.png）。days = 備蓄の目安日数（区分の上限。上限のない区分は下限）
DURATION = {
    "a0d2ff": ("-12h", "12時間未満", 3, False), "0041ff": ("12h-1d", "12時間〜1日未満", 3, False),
    "faf500": ("1d-3d", "1日〜3日未満", 3, False), "ff9900": ("3d-1w", "3日〜1週間未満", 7, False),
    "ff2800": ("1w-2w", "1週間〜2週間未満", 14, False), "b40068": ("2w-", "2週間以上（4週間以上の場合もある）", 14, True),
    "600060": ("4w-", "4週間以上", 28, True),
}
# 土砂災害警戒区域（keikai_*.png）
def _keikai(special, special_plan, warn, warn_plan):
    return {special: ("special", "特別警戒区域（指定済）"), special_plan: ("special_plan", "特別警戒区域（指定予定）"),
            warn: ("warn", "警戒区域（指定済）"), warn_plan: ("warn_plan", "警戒区域（指定予定）")}


LAYERS = {
    "flood": ("01_flood_l2_shinsuishin_data", "洪水（想定最大規模）の浸水深", DEPTH),
    "duration": ("01_flood_l2_keizoku_data", "浸水継続時間（想定最大規模）", DURATION),
    "tsunami": ("04_tsunami_newlegend_data", "津波の浸水深", DEPTH),
    "hightide": ("03_hightide_l2_shinsuishin_data", "高潮の浸水深", DEPTH),
    "dosekiryu": ("05_dosekiryukeikaikuiki", "土砂災害警戒区域（土石流）", _keikai("a50021", "b7334d", "e6c832", "ebd35b")),
    "kyukeisha": ("05_kyukeishakeikaikuiki", "土砂災害警戒区域（急傾斜地の崩壊）", _keikai("fa2800", "fb5333", "fae600", "fbeb33")),
    "jisuberi": ("05_jisuberikeikaikuiki", "土砂災害警戒区域（地すべり）", _keikai("b40028", "c33353", "ff9900", "ffad33")),
}

SOURCES = [
    "出典：ハザードマップポータルサイト（国土交通省・国土地理院）の重ねるハザードマップを加工して作成",
    f"出典：防災科研 J-SHIS 地震ハザードステーション（確率論的地震動予測地図 {JSHIS_VERSION[1:]}年版・表層地盤）を加工して作成",
]
NOTICE = "ハザード情報は想定であり、最新・詳細はお住まいの市町村のハザードマップで確認してください。想定区域外でも安全とは限りません。"


# ---------- 位置 → メッシュコード・タイル番号 ----------
def meshcode250(lat: float, lon: float) -> str:
    """地域メッシュ（4分の1地域メッシュ、約250m）のコード"""
    a = lat * 60
    p, a = int(a // 40), a % 40
    q, a = int(a // 5), a % 5
    r, a = int(a * 60 // 30), (a * 60) % 30
    s, a = int(a // 15), a % 15
    t = int(a // 7.5)
    f = lon - 100
    u, f = int(f), (f - int(f)) * 60
    v, f = int(f // 7.5), f % 7.5
    w, f = int(f * 60 // 45), (f * 60) % 45
    x, f = int(f // 22.5), f % 22.5
    y = int(f // 11.25)
    return f"{p}{u}{q}{v}{r}{w}{s * 2 + x + 1}{t * 2 + y + 1}"


def tile_of(lat: float, lon: float, z: int = ZOOM):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    lr = math.radians(lat)
    y = (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n
    return int(x), int(y), int((x % 1) * 256), int((y % 1) * 256)


def _get(url, timeout=15, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404) or i == tries - 1:  # 404（区域なし）や上限超過は再試行しない
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(1.0)


# ---------- タイルの色で区分を判定 ----------
def classify_tile(layer: str, lat: float, lon: float) -> dict:
    path, title, legend = LAYERS[layer]
    tx, ty, px, py = tile_of(lat, lon)
    url = f"https://disaportaldata.gsi.go.jp/raster/{path}/{ZOOM}/{tx}/{ty}.png"
    base = {"layer": layer, "title": title, "tile": f"{ZOOM}/{tx}/{ty}"}
    try:
        im = Image.open(io.BytesIO(_get(url))).convert("RGBA")
    except urllib.error.HTTPError as e:
        if e.code == 404:  # このタイルに想定区域がない
            return {**base, "status": "out"}
        return {**base, "status": "error", "detail": f"HTTP {e.code}"}
    except Exception as e:  # 通信できない
        return {**base, "status": "error", "detail": type(e).__name__}
    # 地点の周り 5×5 画素のうち、色のある画素で多数決（区域の境界線・点線の色を避ける）
    cols = []
    for dx in range(-2, 3):
        for dy in range(-2, 3):
            x, y = min(255, max(0, px + dx)), min(255, max(0, py + dy))
            r, g, b, a = im.getpixel((x, y))
            if a > 200:
                cols.append("%02x%02x%02x" % (r, g, b))
    center = im.getpixel((px, py))
    if center[3] <= 200 and len(cols) < 13:  # 地点に色がない＝想定区域外
        return {**base, "status": "out"}
    known = [c for c in cols if c in legend]
    if not known:
        return {**base, "status": "unknown", "colors": sorted(set(cols))[:5]}
    hexc = Counter(known).most_common(1)[0][0]
    v = legend[hexc]
    out = {**base, "status": "in", "color": "#" + hexc, "code": v[0], "class": v[1]}
    if legend is DEPTH:
        out["depth_max_m"] = v[2]
    if legend is DURATION:
        out["target_days"], out["open_ended"] = v[2], v[3]
    return out


# ---------- J-SHIS ----------
def jshis(mesh: str) -> dict:
    out = {"meshcode": mesh}
    try:
        url = f"https://www.j-shis.bosai.go.jp/map/api/pshm/{JSHIS_VERSION}/AVR/TTL_MTTL/meshinfo.geojson?meshcode={mesh}"
        d = json.loads(_get(url))
        pr = d["features"][0]["properties"]
        out.update(status="in", p6l=float(pr["T30_I55_PS"]), p6u=float(pr["T30_I60_PS"]), version=JSHIS_VERSION)
    except Exception as e:
        out.update(status="error", detail=type(e).__name__)
    try:
        url = f"https://www.j-shis.bosai.go.jp/map/api/sstrct/V3/meshinfo.geojson?meshcode={mesh}"
        d = json.loads(_get(url))
        pr = d["features"][0]["properties"]
        out.update(arv=float(pr["ARV"]), avs30=float(pr["AVS"]), landform=pr.get("JNAME"))
    except Exception as e:
        out.setdefault("ground_error", type(e).__name__)
    return out


def fetch_all(lat: float, lon: float) -> dict:
    return {
        "fetched_at": time.strftime("%Y-%m-%d %H:%M"),
        "meshcode": meshcode250(lat, lon),
        "quake": jshis(meshcode250(lat, lon)),
        "layers": {k: classify_tile(k, lat, lon) for k in LAYERS},
        "sources": SOURCES, "notice": NOTICE,
    }


def summary(h: dict) -> dict:
    """助言・判定に渡すための要約（日本語のキー）"""
    if not h:
        return {}
    q = h.get("quake", {})
    out = {}
    if q.get("status") == "in":
        out["今後30年に震度6弱以上の揺れに見舞われる確率"] = f"{q['p6l'] * 100:.0f}%"
        out["今後30年に震度6強以上の揺れに見舞われる確率"] = f"{q['p6u'] * 100:.0f}%"
    if q.get("arv") is not None:
        out["表層地盤の増幅率（大きいほど揺れやすい）"] = q["arv"]
    word = {"in": None, "out": "想定区域外（安全とは限らない）", "unknown": "判定できない", "error": "取得できない"}
    for k, v in h.get("layers", {}).items():
        out[v["title"]] = v.get("class") if v["status"] == "in" else word[v["status"]]
    out["注意"] = NOTICE
    out["出典"] = " ／ ".join(SOURCES)
    return out


if __name__ == "__main__":  # 公開の地点で動作確認：東京駅（メッシュ 5339461132）
    assert meshcode250(35.6812, 139.7671) == "5339461132", meshcode250(35.6812, 139.7671)
    print(json.dumps(fetch_all(35.6812, 139.7671), ensure_ascii=False, indent=1))
