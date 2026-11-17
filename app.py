"""
おうち防災チェック — ローカルで動く Web アプリ（デモ用）

起動:
  python app.py            → http://127.0.0.1:8765（ポートは環境変数 PORT で変更可）
  （GEMINI_API_KEY はこのプロセスの環境変数からだけ読む。フロントには渡さない）

API:
  POST /api/detect         間取り図をアップロード → 区画を検出（同じ画像はキャッシュを返す）
  GET  /api/sample         サンプルの間取り図（sample_1k.png）を読み込む
  POST /api/plan/{id}      手直しした区画を保存
  GET  /api/plan/{id}/original  手直し前の検出結果
  GET  /api/houses         保存した家の一覧（サンプルの 1K・一軒家を含む）
  GET  /api/houses/{hid}   家を開く（階ごとの間取り・区画・家具・備蓄・判定履歴）
  POST /api/houses         新しい家  /  POST /api/houses/{hid}/floors  階を追加（画像をアップロード）
  PUT  /api/houses/{hid}   家具・備蓄・縮尺などを保存  /  POST /api/houses/{hid}/reset  家具と手直しを消す
  POST /api/houses/{hid}/photos   家具の写真を追加（転倒防止策の確認用）
  POST /api/measure        写真から転倒防止策を判定（Gemini。mock=true なら仮の判定）
  POST /api/stock          備蓄品の写真から品名・数量・期限を読み取る（mock=true なら仮の読み取り）
  POST /api/label          消火器・火災警報器の写真 → ラベルの製造年・使用期限（mock=true なら仮の読み取り）
  POST /api/map            印刷用の防災マップ（A4・階ごとに1ページ）の PDF
  POST /api/inspect        点検：前回と今回の写真を比べて、変わった所を指摘（mock=true なら仮の指摘）
  GET  /api/houses/{hid}/calendar.ics  点検日を毎年繰り返す予定としてカレンダーに登録する .ics
  POST /api/geocode        住所 → 地図の中心（国土地理院の住所検索。町名・丁目までしか送らない）
  POST /api/houses/{hid}/location  家の場所（緯度経度・住所の全文）をローカルに保存
  POST /api/houses/{hid}/hazard    ハザード情報を取得して保存（2回目からは保存済みを返す。hazard.py）
  GET  /api/houses/{hid}/history  判定の履歴（ビフォー・アフター用。描画に必要な図形つき）
  POST /api/judge          家具の配置を送る → 地震時の判定（judge.py、複数階は house.py で並べる）と SVG 描画用の図形
  POST /api/advise         判定結果を送る → Gemini の助言（全モデル失敗時は定型文）

動作モード（検出は ?mode=、助言は本文の demo / live）:
  通常  同じ画像・同じ判定結果なら保存済みの結果を返し、なければ Gemini を呼ぶ
  demo  撮影用。助言は判定の要点（危険の有無・ふさぐ家具など）が同じ保存済みの結果も使い、Gemini をなるべく呼ばない
  live  保存済みの結果を使わず、必ず Gemini を呼ぶ（実際に動く場面の録画用）。
        検出結果は別の ID（末尾 L）に保存し、サンプルの手直し前データ（v1）を上書きしない
"""

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

BASE = Path(__file__).parent
WEB = BASE / "web"
DATA = BASE / "webdata"
UPLOADS = DATA / "uploads"
CACHE = DATA / "cache"
HOUSES = DATA / "houses"   # 家ごとのデータ（1軒 = 1つの JSON）
PHOTOS = DATA / "photos"   # 家具の写真（家ごとのフォルダ）
MAPS = DATA / "maps"       # 作った防災マップ（PDF と確認用の縮小画像）
for d in (UPLOADS, CACHE, HOUSES, PHOTOS, MAPS):
    d.mkdir(parents=True, exist_ok=True)

# 撮影用サンプルの 1K（make_1k_sample.py で描いた図面）
SAMPLE_IMAGE = BASE / "sample_1k.png"
# デモの「手直し前の検出結果」＝ live で Gemini が実際に返した結果（K の枠が WC・UB まで広い、玄関は土間だけ）。
# Gemini が読まない住戸の外側（共用廊下・MB・扉(MB)）とそのつながりだけ、図面の正解から足す
# （画面 2 には枠を足す機能がなく、共用廊下がないと玄関ドアの外の消火器が「部屋の外」になるため）
SAMPLE_GEMINI = BASE / "sample_1k_gemini.json"
SAMPLE_TRUTH = BASE / "sample_1k_rooms.json"
SAMPLE_TRUTH_CONNECTIONS = BASE / "sample_1k_connections.json"
SAMPLE_OUTSIDE = ("共用廊下", "MB", "扉(MB)")
SAMPLE_SCALE = {"room": "洋室", "area_m2": 10.0}  # Gemini は「洋室 6.2帖」と空白入りで返すので、部分一致で探す

app = FastAPI(title="おうち防災チェック")

# 家の JSON を書き換えるリクエストは1つずつ処理する（自動保存と判定の履歴の追記が同時に起きると、片方の変更が消えるため）
import asyncio  # noqa: E402
import re as _re  # noqa: E402

_house_lock = asyncio.Lock()
_HOUSE_WRITE = _re.compile(r"^/api/(judge$|houses/[^/]+(/(location|hazard|reset))?$)")


@app.middleware("http")
async def serialize_house_writes(request, call_next):
    if request.method in ("POST", "PUT") and _HOUSE_WRITE.match(request.url.path):
        async with _house_lock:
            return await call_next(request)
    return await call_next(request)


def image_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def store_image(data: bytes, suffix: str) -> tuple[str, Path]:
    iid = image_id(data)
    path = UPLOADS / f"{iid}{suffix}"
    if not path.exists():
        path.write_bytes(data)
    return iid, path


def read_plan(path: Path) -> dict:
    """区画の保存ファイルを {"items", "connections"} で読む（古い形式の配列にも対応）"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {"items": data, "connections": []}
    return {"items": data.get("items", []), "connections": data.get("connections") or []}


def write_plan(path: Path, items: list, connections: list) -> None:
    path.write_text(json.dumps({"items": items, "connections": connections}, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def find_image(iid: str) -> Path:
    iid = iid.removesuffix("L")  # live モードの ID は同じ画像を指す
    for p in UPLOADS.glob(f"{iid}.*"):
        return p
    raise HTTPException(404, "間取り図が見つかりません")


def plan_response(iid: str, path: Path, cached: bool, model: str | None = None) -> dict:
    fixed_path = CACHE / f"{iid}_fixed.json"
    plan = read_plan(fixed_path if fixed_path.exists() else CACHE / f"{iid}.json")
    with Image.open(path) as im:
        w, h = im.size
    meta_path = CACHE / f"{iid}_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return {
        "id": iid, "image_url": f"/uploads/{path.name}", "width": w, "height": h,
        "items": plan["items"], "connections": plan["connections"], "edited": fixed_path.exists(), "cached": cached, "model": model,
        "scale_hint": meta.get("scale_hint"),
    }


def sample_detection() -> tuple[list, list]:
    """デモの手直し前の検出結果：Gemini の結果＋住戸の外側（共用廊下・MB）"""
    gem = json.loads(SAMPLE_GEMINI.read_text(encoding="utf-8"))
    truth = json.loads(SAMPLE_TRUTH.read_text(encoding="utf-8"))
    truth_conns = json.loads(SAMPLE_TRUTH_CONNECTIONS.read_text(encoding="utf-8"))
    items = gem["items"] + [it for it in truth if it["label"] in SAMPLE_OUTSIDE]
    conns = gem["connections"] + [c for c in truth_conns if c["from"] in SAMPLE_OUTSIDE or c["to"] in SAMPLE_OUTSIDE]
    return items, conns


def seed_sample() -> None:
    """サンプル画像の検出結果をキャッシュに入れておく（デモで Gemini の待ち時間をなくす）"""
    if not (SAMPLE_IMAGE.exists() and SAMPLE_GEMINI.exists()):
        return
    iid, _ = store_image(SAMPLE_IMAGE.read_bytes(), ".png")
    items, conns = sample_detection()
    write_plan(CACHE / f"{iid}.json", items, conns)  # 毎回書き直す（手直しの結果は _fixed.json に別に残る）
    (CACHE / f"{iid}_meta.json").write_text(
        json.dumps({"scale_hint": SAMPLE_SCALE}, ensure_ascii=False), encoding="utf-8")


seed_sample()


# ---------- 家（複数階）----------
HOUSE_META = BASE / "house_meta.json"


def house_path(hid: str) -> Path:
    if not hid.replace("-", "").isalnum():
        raise HTTPException(400, "家の ID が不正です")
    return HOUSES / f"{hid}.json"


def load_house(hid: str) -> dict:
    p = house_path(hid)
    if not p.exists():
        raise HTTPException(404, "家が見つかりません")
    return json.loads(p.read_text(encoding="utf-8"))


def save_house(h: dict) -> None:
    """一時ファイルに書いてから置き換える（書きかけのファイルを残さない）"""
    h["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    path = house_path(h["id"])
    tmp = path.with_suffix(f".{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


DEFAULT_HOUSEHOLD = {"adult": 1, "child": 0, "infant": 0, "elder": 0, "pet": 0}


def new_house(hid: str, name: str, floors: list[dict], sample: bool = False, household: dict | None = None) -> dict:
    return {"id": hid, "name": name, "sample": sample, "rental": not sample or hid == "sample-1k",
            "household": household or dict(DEFAULT_HOUSEHOLD),
            "floors": floors, "objects": [], "history": [], "created": time.strftime("%Y-%m-%d %H:%M:%S")}


SAMPLE_LOCATIONS = {
    "sample-1k": {"lat": 35.7067, "lon": 139.8683, "label": "東京都江戸川区役所の付近（デモ用の地点）"},
    "sample-house": {"lat": 35.7434, "lon": 139.8472, "label": "東京都葛飾区役所の付近（デモ用の地点）"},
}


def seed_locations() -> None:
    for hid, loc in SAMPLE_LOCATIONS.items():
        if house_path(hid).exists():
            h = load_house(hid)
            if hid == "sample-1k" and not h.get("room_floor"):  # サンプルの 1K は2階の部屋
                h["room_floor"] = 2
                save_house(h)
            if not h.get("location"):
                from hazard import meshcode250
                h["location"] = {**loc, "address": loc["label"], "meshcode": meshcode250(loc["lat"], loc["lon"]), "demo": True}
                save_house(h)


def seed_houses() -> None:
    """サンプルの家：1K（make_1k_sample.py）と、架空の2階建て一軒家（make_house_sample.py で作った図面）"""
    if SAMPLE_IMAGE.exists():
        iid, _ = store_image(SAMPLE_IMAGE.read_bytes(), ".png")
        floors_1k = [{"id": "1F", "plan_id": iid, "scale": SAMPLE_SCALE}]
        if not house_path("sample-1k").exists():
            save_house(new_house("sample-1k", "サンプル（1K の賃貸）", floors_1k, True))
        else:  # 図面を差し替えたときは新しい画像を指す（前の図面に置いた家具は位置が合わないので消す。家の場所はそのまま）
            h = load_house("sample-1k")
            if h["floors"] != floors_1k:
                h.update(floors=floors_1k, objects=[], history=[])
                save_house(h)
    if HOUSE_META.exists():
        meta = json.loads(HOUSE_META.read_text(encoding="utf-8"))
        floors = []
        for f in meta["floors"]:
            iid, _ = store_image((BASE / f["image"]).read_bytes(), ".png")
            cache = CACHE / f"{iid}.json"
            if not cache.exists():  # 正解の区画（図面を描いたときの座標）を検出結果として入れておく
                write_plan(cache, json.loads((BASE / f["rooms_json"]).read_text(encoding="utf-8")),
                           json.loads((BASE / f["connections_json"]).read_text(encoding="utf-8")))
            (CACHE / f"{iid}_meta.json").write_text(json.dumps({"scale_hint": f["scale_hint"]}, ensure_ascii=False), encoding="utf-8")
            floors.append({"id": f["id"], "plan_id": iid, "scale": f["scale_hint"]})
        if not house_path("sample-house").exists():
            save_house(new_house("sample-house", meta["name"], floors, True,
                                 {"adult": 2, "child": 1, "infant": 1, "elder": 0, "pet": 0}))
        else:  # 図面を描き直したときは、新しい画像を指すようにする（家具などはそのまま）
            h = load_house("sample-house")
            if "household" not in h:  # 家族構成を入れる前に作ったサンプル
                h["household"] = {"adult": 2, "child": 1, "infant": 1, "elder": 0, "pet": 0}
                save_house(h)
            if [f["plan_id"] for f in h["floors"]] != [f["plan_id"] for f in floors]:
                h["floors"] = floors
                save_house(h)


seed_houses()
seed_locations()


@app.get("/api/houses")
def list_houses():
    out = []
    for p in sorted(HOUSES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        h = json.loads(p.read_text(encoding="utf-8"))
        out.append({"id": h["id"], "name": h["name"], "sample": h.get("sample", False), "floors": [f["id"] for f in h["floors"]],
                    "objects": len(h.get("objects", [])), "updated": h.get("updated"), "judged": len(h.get("history", []))})
    return {"houses": out}


async def house_response(h: dict, mode: str = "") -> dict:
    floors = []
    for f in h["floors"]:
        path = find_image(f["plan_id"])
        plan = await detect_plan(f["plan_id"], path, mode) if mode == "live" else plan_response(f["plan_id"], path, cached=True)
        floors.append({"id": f["id"], "scale": f.get("scale") or plan.get("scale_hint"), "plan": plan})
    return {**{k: v for k, v in h.items() if k != "floors"}, "floors": floors,
            "history": [{k: v for k, v in x.items() if k not in ("result", "geometry", "transforms", "snapshot")}
                        for x in h.get("history", [])]}


@app.get("/api/houses/{hid}")
async def get_house(hid: str, mode: str = ""):
    # live モードでは各階を Gemini で検出し直す（家の保存内容は書き換えない）
    return await house_response(load_house(hid), mode)


class NewHouseBody(BaseModel):
    name: str = "わが家"


@app.post("/api/houses")
def create_house(body: NewHouseBody):
    h = new_house(uuid.uuid4().hex[:10], body.name or "わが家", [])
    save_house(h)
    return {"id": h["id"]}


@app.post("/api/houses/{hid}/floors")
async def add_floor(hid: str, file: UploadFile = File(...), floor: str = "", mode: str = ""):
    h = load_house(hid)
    data = await file.read()
    suffix = Path(file.filename or "").suffix.lower() or ".png"
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, "PNG / JPEG / WebP の画像を選んでください")
    iid, path = store_image(data, suffix)
    plan = await detect_plan(iid, path, mode)
    fid = floor or f"{len(h['floors']) + 1}F"
    h["floors"] = [f for f in h["floors"] if f["id"] != fid] + [{"id": fid, "plan_id": plan["id"], "scale": plan.get("scale_hint")}]
    save_house(h)
    return await house_response(h)


class HouseBody(BaseModel):
    name: str | None = None
    inspections: list[dict] | None = None  # 点検日 [{"md": "09-01", "name": "防災の日"}]
    room_floor: int | None = None          # 部屋の階（1階建ての家・マンションの部屋向け）
    objects: list[dict] | None = None
    scales: dict | None = None   # {"1F": {"room", "area_m2"}}
    rental: bool | None = None
    household: dict | None = None


@app.put("/api/houses/{hid}")
def update_house(hid: str, body: HouseBody):
    h = load_house(hid)
    if body.name is not None:
        h["name"] = body.name
    if body.objects is not None:
        h["objects"] = body.objects
    if body.rental is not None:
        h["rental"] = body.rental
    if body.household is not None:
        h["household"] = body.household
    if body.inspections is not None:
        h["inspections"] = body.inspections
    if body.room_floor is not None:
        h["room_floor"] = max(1, body.room_floor)
    for f in h["floors"]:
        if body.scales and body.scales.get(f["id"]):
            f["scale"] = body.scales[f["id"]]
    save_house(h)
    return {"ok": True}


@app.post("/api/houses/{hid}/photos")
async def add_photo(hid: str, file: UploadFile = File(...)):
    load_house(hid)
    data = await file.read()
    suffix = Path(file.filename or "").suffix.lower() or ".jpg"
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, "PNG / JPEG / WebP の写真を選んでください")
    pid = hashlib.sha256(data).hexdigest()[:16]
    d = PHOTOS / hid
    d.mkdir(exist_ok=True)
    path = d / f"{pid}{suffix}"
    if not path.exists():
        path.write_bytes(data)
    return {"id": pid, "url": f"/photos/{hid}/{path.name}", "name": file.filename}


class MeasureBody(BaseModel):
    demo: bool = False          # デモモード：保存済みの結果だけ使い、なければ仮の判定（Gemini を呼ばない）
    house_id: str
    photo_ids: list[str]
    name: str                 # 家具の名前（本棚・冷蔵庫など）
    mock: bool = False        # 写真が届くまでの確認用：Gemini を呼ばずに仮の判定を返す
    live: bool = False        # 保存済みの判定を使わず、必ず Gemini を呼ぶ


@app.post("/api/measure")
async def measure_api(body: MeasureBody):
    from measure import analyze, mock

    if body.mock:
        return {**mock(body.name), "source": "mock", "model": None, "cached": False}
    paths = []
    for pid in body.photo_ids:
        found = list((PHOTOS / body.house_id).glob(f"{pid}.*"))
        if not found:
            raise HTTPException(404, "写真が見つかりません")
        paths.append(found[0])
    if not paths:
        raise HTTPException(400, "写真を追加してください")
    key = hashlib.sha256(json.dumps([sorted(body.photo_ids), body.name], ensure_ascii=False).encode()).hexdigest()[:16]
    cache = CACHE / f"measure_{key}.json"
    if cache.exists() and not body.live:  # 同じ写真なら Gemini を呼ばない
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    if body.demo:
        return {**mock(body.name), "source": "mock", "model": None, "cached": False}
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(500, "サーバーに GEMINI_API_KEY が設定されていません")
    from gemini_util import AllModelsFailed

    try:
        result, used = await run_in_threadpool(analyze, paths, body.name)
    except AllModelsFailed:
        raise HTTPException(503, "Gemini が混み合っていて、写真を判定できませんでした。少し時間をおいて試すか、手で設定してください")
    out = {**result, "source": "gemini", "model": used}
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {**out, "cached": False}


class StockBody(BaseModel):
    demo: bool = False          # デモモード：保存済みの結果だけ使い、なければ仮の判定（Gemini を呼ばない）
    house_id: str
    photo_ids: list[str]
    spot: str                 # 置き場所の名前（水・非常食・懐中電灯など）
    mock: bool = False
    live: bool = False


@app.post("/api/stock")
async def stock_api(body: StockBody):
    from stock import analyze, mock

    if body.mock:
        return {**mock(body.spot), "source": "mock", "model": None, "cached": False}
    paths = []
    for pid in body.photo_ids:
        found = list((PHOTOS / body.house_id).glob(f"{pid}.*"))
        if not found:
            raise HTTPException(404, "写真が見つかりません")
        paths.append(found[0])
    if not paths:
        raise HTTPException(400, "写真を追加してください")
    key = hashlib.sha256(json.dumps(["stock", sorted(body.photo_ids)]).encode()).hexdigest()[:16]
    cache = CACHE / f"stock_{key}.json"
    if cache.exists() and not body.live:
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    if body.demo:
        return {**mock(body.spot), "source": "mock", "model": None, "cached": False}
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(500, "サーバーに GEMINI_API_KEY が設定されていません")
    from gemini_util import AllModelsFailed

    try:
        result, used = await run_in_threadpool(analyze, paths, body.spot)
    except AllModelsFailed:
        raise HTTPException(503, "Gemini が混み合っていて、写真を読み取れませんでした。少し時間をおいて試すか、手で入力してください")
    out = {**result, "source": "gemini", "model": used}
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {**out, "cached": False}


class LabelBody(BaseModel):
    house_id: str
    photo_ids: list[str]
    key: str                  # extinguisher（消火器）/ alarm（住宅用火災警報器）
    mock: bool = False
    live: bool = False
    demo: bool = False


@app.post("/api/label")
async def label_api(body: LabelBody):
    """消火器・住宅用火災警報器のラベルから、製造年・使用期限を読み取る（equipment.py）"""
    from equipment import analyze, mock

    if body.mock:
        return {**mock(body.key), "source": "mock", "model": None, "cached": False}
    paths = []
    for pid in body.photo_ids:
        found = list((PHOTOS / body.house_id).glob(f"{pid}.*"))
        if not found:
            raise HTTPException(404, "写真が見つかりません")
        paths.append(found[0])
    if not paths:
        raise HTTPException(400, "写真を追加してください")
    key = hashlib.sha256(json.dumps(["label", body.key, sorted(body.photo_ids)]).encode()).hexdigest()[:16]
    cache = CACHE / f"label_{key}.json"
    if cache.exists() and not body.live:
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    if body.demo:
        return {**mock(body.key), "source": "mock", "model": None, "cached": False}
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(500, "サーバーに GEMINI_API_KEY が設定されていません")
    from gemini_util import AllModelsFailed

    try:
        result, used = await run_in_threadpool(analyze, paths, body.key)
    except AllModelsFailed:
        raise HTTPException(503, "Gemini が混み合っていて、ラベルを読み取れませんでした。少し時間をおいて試すか、手で入力してください")
    out = {**result, "source": "gemini", "model": used}
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {**out, "cached": False}


class MapBody(BaseModel):
    house_id: str | None = None
    house_name: str = "わが家"
    created: str = ""
    floors: list[dict]          # [{"id", "plan_id", "items"}]
    transforms: list[dict]
    geometry: dict
    result: dict
    supplies: list[dict] = []   # [{"name", "key", "label", "unusable"}]
    equipment: list[dict] = []  # 設備・防災用品 [{"name", "key", "label", "unusable"}]
    steps: list[str] = []       # 地震が起きたら
    escape: dict = {}           # 階 → 逃げ道の説明（行のリスト）
    stock: dict = {}            # 備蓄のまとめ
    beds: list[dict] = []       # 家族全員の寝る位置 [{"who_ja", "bed"}]
    hazard_line: str = ""       # この場所の想定（1行）
    hazard_notes: list[str] = []  # ハザード情報の注意と出典
    persons: list[dict] = []    # 家族全員の寝る位置と逃げ道 [{"who_ja", "room", "geometry": {"bed", "routes", "blocked"}}]


@app.post("/api/map")
def map_api(body: MapBody):
    from mapgen import build_pdf

    floors = [{"id": f["id"], "image": find_image(f["plan_id"]), "items": f["items"]} for f in body.floors]
    pdf, pages = build_pdf(body.model_dump(), floors)
    stem = f"{body.house_id or 'map'}_{time.strftime('%Y%m%d_%H%M%S')}"
    (MAPS / f"{stem}.pdf").write_bytes(pdf)
    for i, im in enumerate(pages, 1):  # 確認用の縮小画像
        im.resize((im.width // 2, im.height // 2)).save(MAPS / f"{stem}_p{i}.png")
    name = f"bousai_map_{time.strftime('%Y%m%d')}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Map-Stem": stem})


class InspectBody(BaseModel):
    demo: bool = False          # デモモード：保存済みの結果だけ使い、なければ仮の判定（Gemini を呼ばない）
    house_id: str
    kind: str                  # "furniture"（家具の転倒防止策）/ "stock"（備蓄品）
    name: str                  # 家具・置き場所の名前
    before_ids: list[str]      # 前回の写真
    after_ids: list[str]       # 今回の写真
    mock: bool = False
    live: bool = False


@app.post("/api/inspect")
async def inspect_api(body: InspectBody):
    from inspect_photos import compare, mock

    if body.mock:
        return {**mock(body.kind, body.name), "source": "mock", "model": None, "cached": False}

    def paths(ids):
        out = []
        for pid in ids:
            found = list((PHOTOS / body.house_id).glob(f"{pid}.*"))
            if not found:
                raise HTTPException(404, "写真が見つかりません")
            out.append(found[0])
        return out
    before, after = paths(body.before_ids), paths(body.after_ids)
    if not before or not after:
        raise HTTPException(400, "前回と今回の写真がそれぞれ必要です")
    key = hashlib.sha256(json.dumps(["inspect", body.kind, body.name, body.before_ids, body.after_ids], ensure_ascii=False).encode()).hexdigest()[:16]
    cache = CACHE / f"inspect_{key}.json"
    if cache.exists() and not body.live:
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    if body.demo:
        return {**mock(body.kind, body.name), "source": "mock", "model": None, "cached": False}
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(500, "サーバーに GEMINI_API_KEY が設定されていません")
    from gemini_util import AllModelsFailed

    try:
        result, used = await run_in_threadpool(compare, body.kind, body.name, before, after)
    except AllModelsFailed:
        raise HTTPException(503, "Gemini が混み合っていて、写真を比べられませんでした。少し時間をおいて試してください")
    out = {**result, "source": "gemini", "model": used}
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {**out, "cached": False}


def fold(line: str) -> str:
    """iCalendar の行の折り返し（75 オクテットごと。UTF-8 の文字の途中では切らない）"""
    out, cur = [], b""
    for ch in line:
        bch = ch.encode("utf-8")
        if len(cur) + len(bch) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += bch
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


DEFAULT_INSPECTIONS = [{"md": "09-01", "name": "防災の日"}, {"md": "01-17", "name": "阪神・淡路大震災の日"},
                       {"md": "03-11", "name": "東日本大震災の日"}]


@app.get("/api/houses/{hid}/calendar.ics")
def calendar_ics(hid: str):
    import datetime as dt

    h = load_house(hid)
    dates = h.get("inspections") or DEFAULT_INSPECTIONS
    today = dt.date.today()
    stamp = dt.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ouchi-bousai-check//JA", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{h['name']} の防災点検"]
    desc = ("おうち防災チェックの点検日です。\\n"
            "・転倒防止策（L字金具・突っ張り棒・ベルトなど）の写真を撮り直す\\n"
            "・家具の位置が変わっていないか\\n"
            "・備蓄品の写真を撮り直し、期限と量を確認する\\n"
            "・防災マップを印刷し直して貼り替える")
    for i, x in enumerate(dates):
        mth, day = (int(v) for v in x["md"].split("-"))
        first = dt.date(today.year, mth, day)
        if first < today:
            first = dt.date(today.year + 1, mth, day)
        lines += ["BEGIN:VEVENT", f"UID:{hid}-{x['md']}@ouchi-bousai-check", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{first:%Y%m%d}", f"DTEND;VALUE=DATE:{first + dt.timedelta(days=1):%Y%m%d}",
                  "RRULE:FREQ=YEARLY", f"SUMMARY:防災点検（{x.get('name') or '点検日'}）：{h['name']}",
                  f"DESCRIPTION:{desc}", "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:明日は防災点検の日です",
                  "TRIGGER:-P1D", "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    ics = "\r\n".join(fold(x) for x in lines) + "\r\n"
    return Response(ics.encode("utf-8"), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="bousai_tenken.ics"'})


class GeocodeBody(BaseModel):
    address: str


def truncate_address(addr: str) -> str:
    """外部に送る住所を、町名・丁目までにする（番地・号・建物名は送らない）"""
    import re
    import unicodedata

    a = unicodedata.normalize("NFKC", addr).replace(" ", "").replace("　", "")
    m = re.match(r"^(.*?[0-9一二三四五六七八九十]+丁目)", a)
    if m:
        return m.group(1)
    m = re.match(r"^(.*?)[0-9]", a)  # 最初の数字の手前まで（町名）
    return (m.group(1) if m else a).rstrip("-ー−")


@app.post("/api/geocode")
def geocode(body: GeocodeBody):
    import urllib.parse
    import urllib.request

    sent = truncate_address(body.address)
    if len(sent) < 3:
        raise HTTPException(400, "町名まで入れてください")
    url = "https://msearch.gsi.go.jp/address-search/AddressSearch?q=" + urllib.parse.quote(sent)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ouchi-bousai-check/1.0"}), timeout=10) as r:
            res = json.loads(r.read())
    except Exception:
        raise HTTPException(503, "住所検索に接続できませんでした。地図を動かしてピンを置いてください")
    if not res:
        return {"sent": sent, "found": False}
    lon, lat = res[0]["geometry"]["coordinates"]
    return {"sent": sent, "found": True, "lat": lat, "lon": lon, "title": res[0]["properties"].get("title")}


class LocationBody(BaseModel):
    lat: float
    lon: float
    address: str | None = None   # 住所の全文（ローカルにだけ保存。外部には送らない）


@app.post("/api/houses/{hid}/location")
def set_location(hid: str, body: LocationBody):
    from hazard import meshcode250, tile_of

    h = load_house(hid)
    old = h.get("location") or {}
    mesh = meshcode250(body.lat, body.lon)
    h["location"] = {"lat": round(body.lat, 6), "lon": round(body.lon, 6), "address": body.address or old.get("address"),
                     "meshcode": mesh}
    # 場所が変わったら（メッシュかタイルが変わったら）、保存済みのハザード情報を捨てる
    same = old.get("meshcode") == mesh and old.get("lat") is not None and \
        tile_of(old["lat"], old["lon"])[:2] == tile_of(body.lat, body.lon)[:2]
    if not same:
        h.pop("hazard", None)
    save_house(h)
    return {"ok": True, "location": h["location"], "hazard_kept": same and "hazard" in h}


@app.post("/api/houses/{hid}/hazard")
async def get_hazard(hid: str, refresh: bool = False):
    from hazard import fetch_all

    h = load_house(hid)
    loc = h.get("location")
    if not loc:
        raise HTTPException(400, "先に家の場所を設定してください")
    if h.get("hazard") and not refresh:  # 2回目からは通信しない（取得できなかった項目だけ取り直す）
        from hazard import classify_tile, jshis
        hz, changed = h["hazard"], False
        if hz["quake"].get("status") == "error" or "arv" not in hz["quake"]:
            q = await run_in_threadpool(jshis, hz["meshcode"])
            if q.get("status") == "in":
                hz["quake"], changed = q, True
        for k, v in list(hz["layers"].items()):
            if v["status"] == "error":
                nv = await run_in_threadpool(classify_tile, k, loc["lat"], loc["lon"])
                if nv["status"] != "error":
                    hz["layers"][k], changed = nv, True
        if changed:
            save_house(h)
        return {**hz, "cached": True}
    hz = await run_in_threadpool(fetch_all, loc["lat"], loc["lon"])
    # 全部取得できなかったときは保存しない（次に開いたときに取り直す）
    if all(v["status"] == "error" for v in hz["layers"].values()) and hz["quake"].get("status") == "error":
        return {**hz, "cached": False, "saved": False}
    h["hazard"] = hz
    save_house(h)
    return {**hz, "cached": False, "saved": True}


@app.get("/api/houses/{hid}/history")
def house_history(hid: str):
    h = load_house(hid)
    return {"history": [{"index": i, **x} for i, x in enumerate(h.get("history", []))]}


@app.post("/api/houses/{hid}/reset")
def reset_house(hid: str):
    """撮影・デモ用：家具と備蓄品を消し、区画の手直しも消す"""
    h = load_house(hid)
    h["objects"] = []
    h["history"] = []
    for f in h["floors"]:
        (CACHE / f"{f['plan_id']}_fixed.json").unlink(missing_ok=True)
    save_house(h)
    return {"ok": True}


async def detect_plan(iid: str, path: Path, mode: str) -> dict:
    """保存済みの検出結果を返すか、Gemini で検出する（live は必ず Gemini）"""
    if mode == "live":
        live_id = f"{iid}L"
        meta = CACHE / f"{iid}_meta.json"
        if meta.exists():  # 縮尺の目安（サンプルの面積など）は引き継ぐ
            (CACHE / f"{live_id}_meta.json").write_text(meta.read_text(encoding="utf-8"), encoding="utf-8")
        (CACHE / f"{live_id}_fixed.json").unlink(missing_ok=True)
        iid = live_id
    elif (CACHE / f"{iid}.json").exists():
        return plan_response(iid, path, cached=True)

    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(500, "サーバーに GEMINI_API_KEY が設定されていません")
    from detect_rooms import detect as gemini_detect
    from gemini_util import AllModelsFailed, last_model

    try:
        items, connections = await run_in_threadpool(gemini_detect, path, None)
    except AllModelsFailed:
        raise HTTPException(503, "Gemini が混み合っていて、間取りを読み取れませんでした。少し時間をおいて試してください")
    write_plan(CACHE / f"{iid}.json", items, connections)
    return plan_response(iid, path, cached=False, model=last_model())


@app.post("/api/detect")
async def detect(file: UploadFile = File(...), mode: str = ""):
    data = await file.read()
    suffix = Path(file.filename or "").suffix.lower() or ".png"
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, "PNG / JPEG / WebP の画像を選んでください")
    iid, path = store_image(data, suffix)
    return await detect_plan(iid, path, mode)


@app.get("/api/sample")
async def sample(mode: str = ""):
    if not SAMPLE_IMAGE.exists():
        raise HTTPException(404, "サンプル画像がありません")
    iid, path = store_image(SAMPLE_IMAGE.read_bytes(), ".png")
    return await detect_plan(iid, path, mode)


class PlanBody(BaseModel):
    items: list[dict]
    connections: list[dict] = []


@app.post("/api/plan/{iid}")
def save_plan(iid: str, body: PlanBody):
    if not (CACHE / f"{iid}.json").exists():
        raise HTTPException(404, "間取りが見つかりません")
    write_plan(CACHE / f"{iid}_fixed.json", body.items, body.connections)
    return {"ok": True}


@app.get("/api/plan/{iid}/original")
def original_plan(iid: str):
    path = CACHE / f"{iid}.json"
    if not path.exists():
        raise HTTPException(404, "間取りが見つかりません")
    return read_plan(path)


WHO_JA = {"infant": "乳幼児", "elder": "高齢者", "child": "子ども", "adult": "大人"}
WHO_ORDER = ["infant", "elder", "child", "adult"]  # 危険があるときに優先して見せる順


class JudgeBody(BaseModel):
    house_id: str | None = None
    floors: list[dict]          # [{"id", "plan_id", "items", "connections", "scale": {"room", "area_m2"}}]（下の階から）
    bed: dict | None = None     # {"floor", "cx", "cy"（その階の画像の px）, "w", "d"（m）, "facing"（足側）}
    beds: list[dict] = []       # 家族全員の寝る位置 [{"id", "who", "floor", "cx", "cy", "w", "d", "facing"}]
    furniture: list[dict] = []  # [{"floor", "name", "cx", "cy"（px）, "w", "d", "h"（m）, "facing"}]
    supplies: list[dict] = []   # [{"floor", "name", "key", "x", "y"（px）}]
    equipment: list[dict] = []  # 設備・防災用品 [{"floor", "key", "name", "x", "y"（px）, "label": {"made_year", "expiry"}}]
    rental: bool = True
    snapshot: dict | None = None  # 履歴に残す画面の状態（家具・備蓄品・区画）。ビフォー・アフターの描画用


def pick(items, type_, words):
    for w in words:
        for it in items:
            if it["type"] == type_ and w in it["label"]:
                return it["label"]
    return None


@app.post("/api/judge")
def judge_api(body: JudgeBody):
    from house import compose, to_combined
    from judge import geometry, judge_core

    beds = body.beds or ([body.bed] if body.bed else [])
    if not beds:
        raise HTTPException(400, "ベッド（寝る位置）を置いてください")
    floors = [{"id": f["id"], "image": find_image(f["plan_id"]), "items": f["items"],
               "connections": f.get("connections") or [], "scale": f.get("scale")} for f in body.floors]
    try:
        C = compose(floors, CACHE)
    except ValueError as e:
        raise HTTPException(400, str(e))
    T = {t["id"]: t for t in C["transforms"]}
    pre, ppm = C["prefix"], C["ppm"]

    # 玄関は下の階から探す。バルコニーはすべての階
    exit_room = exit_door = None
    for f in body.floors:
        r = pick(f["items"], "room", ["玄関"])
        if r:
            d = pick(f["items"], "door", ["玄関"]) or next((it["label"] for it in f["items"] if it["type"] == "door"), None)
            exit_room, exit_door = pre(f["id"], r), pre(f["id"], d) if d else None
            break
    if not exit_room or not exit_door:
        raise HTTPException(400, "玄関（部屋）と玄関ドアの枠が必要です。枠の確認で追加・名前の変更をしてください")
    balconies = [pre(f["id"], it["label"]) for f in body.floors for it in f["items"]
                 if it["type"] == "room" and ("バルコニー" in it["label"] or "ベランダ" in it["label"])]

    def m(o, x, y):
        t = T.get(o.get("floor")) or C["transforms"][0]
        cx, cy = to_combined(t, x, y)
        return [cx / ppm, cy / ppm]

    b = beds[0]
    layout = {
        "image": str(C["image"]), "plan_items": C["items"], "connections": C["connections"],
        "rental": body.rental, "scale_ref": C["scale_ref"],
        "exit_room": exit_room, "exit_door": exit_door, "balcony_room": balconies,
        "bed": {"name": "ベッド", "center": m(b, b["cx"], b["cy"]), "width": b["w"], "depth": b["d"], "facing": b["facing"]},
        "furniture": [{"name": f["name"], "center": m(f, f["cx"], f["cy"]), "width": f["w"], "depth": f["d"],
                       "height": f["h"], "facing": f["facing"], "measure": f.get("measure") or "none",
                       "measure_types": f.get("measure_types") or []} for f in body.furniture],
        "items": [{"name": s["name"], "key": s.get("key"), "at_m": m(s, s["x"], s["y"])} for s in body.supplies],
    }
    if body.equipment:
        layout["equipment"] = [{"key": e["key"], "name": e["name"], "label": e.get("label"), "at_m": m(e, e["x"], e["y"])}
                               for e in body.equipment]
    if body.equipment or any(s.get("key") == "bag" for s in body.supplies):
        # 住宅用火災警報器：家族全員の寝る位置の部屋と、寝る部屋が2階以上にあるときの（上の階の）階段
        layout["all_beds"] = [{"center": m(b, b["cx"], b["cy"])} for b in beds]
        ids = [f["id"] for f in body.floors]
        upper = {b.get("floor") for b in beds if b.get("floor") in ids[1:]}
        layout["alarm_stairs"] = [pre(f["id"], it["label"]) for f in body.floors if f["id"] in ids[1:]
                                  for it in f["items"] if it["type"] == "room" and "階段" in it["label"]] if upper else []
    # 寝る位置ごとに判定する（家具・備蓄品は共通）
    persons = []
    for i, b in enumerate(beds):
        layout["bed"] = {"name": "ベッド", "center": m(b, b["cx"], b["cy"]), "width": b["w"], "depth": b["d"], "facing": b["facing"]}
        try:
            result, ctx = judge_core(layout, BASE)
        except SystemExit as e:  # judge.py の「見つかりません」
            raise HTTPException(400, str(e))
        if C["multi"]:
            result["前提"]["階"] = [t["id"] for t in C["transforms"]]
            result["前提"]["階段"] = "上下の階の「階段」の枠をつなぎ、階段の中を歩いた距離で数える"
        who = b.get("who") or "adult"
        result["寝る位置"]["誰の寝る位置か"] = WHO_JA.get(who, who)
        persons.append({"id": b.get("id", i), "who": who, "who_ja": WHO_JA.get(who, who),
                        "room": result["寝る位置"]["場所"].replace("（中心指定）", ""), "result": result, "geometry": geometry(ctx)})
    # 先頭（代表）：乳幼児・高齢者・子どもで危険がある人を優先
    def priority(p_):
        R = p_["result"]
        on_bed = any(f["a_寝る位置にかかる"] for f in R["家具ごとの判定"])
        exit_ok = R["c_玄関への避難経路"]["地震後に到達できる"]
        alt_ok = (R.get("d_バルコニーへの避難経路") or {}).get("地震後に到達できる") or             (R.get("f_階段が使えない場合") or {}).get("階段を使わずにバルコニーへ逃げられる")
        level = 0 if on_bed or (not exit_ok and not alt_ok) else 1 if not exit_ok else 2  # 0 危険 / 1 注意 / 2 安全
        return (level, WHO_ORDER.index(p_["who"]) if p_["who"] in WHO_ORDER else 9)
    persons.sort(key=priority)
    result = persons[0]["result"]
    out = {"result": result, "geometry": persons[0]["geometry"], "persons": persons, "transforms": C["transforms"],
           "combined": {"width": C["width"], "height": C["height"]}, "multi": C["multi"]}
    if body.house_id:
        try:
            h = load_house(body.house_id)
            measured = sum(1 for f in body.furniture if (f.get("measure") or "none") != "none")
            summary = [{"who": p_["who_ja"], "room": p_["room"], "c": p_["result"]["c_玄関への避難経路"]["地震後に到達できる"],
                        "bed": any(f["a_寝る位置にかかる"] for f in p_["result"]["家具ごとの判定"])} for p_ in persons]
            h.setdefault("history", []).append({
                "at": time.strftime("%Y-%m-%d %H:%M:%S"), "result": result, "measured": measured,
                "geometry": out["geometry"], "transforms": out["transforms"], "snapshot": body.snapshot, "persons": summary,
                "objects": len(body.furniture) + len(body.supplies) + len(body.equipment) + 1})
            h["history"] = h["history"][-30:]
            save_house(h)
        except HTTPException:
            pass
    return out


class AdviseBody(BaseModel):
    result: dict
    rental: bool = True
    house_id: str | None = None
    stock: dict | None = None   # 備蓄の日数（目安・全体・地震後に使える分）。画面で集計したもの
    plan_id: str | None = None
    demo: bool = False
    live: bool = False


def signature(result: dict) -> str:
    """判定の要点（距離などの数値を除く）。demo モードで、ほぼ同じ配置の保存済み助言を使い回すため"""
    def route(r):
        return [bool(r and r.get("地震後に到達できる")), sorted((r or {}).get("ふさいでいる家具", []))]
    sig = {
        "家具": sorted([f["家具"], f["倒れる向き"], f["a_寝る位置にかかる"], f["a_頭側にかかる"], sorted(f["b_ふさぐドア"])]
                     for f in result.get("家具ごとの判定", [])),
        "c": route(result.get("c_玄関への避難経路")),
        "d": route(result.get("d_バルコニーへの避難経路")),
        "e": sorted([i["名前"], bool(i["下敷きになる"]), *route(i)] for i in result.get("e_備蓄品・懐中電灯", [])),
        "hz": result.get("家の場所のハザード"),  # ハザード情報の有無・内容が変われば助言も作り直す
        "stock": result.get("備蓄の日数"), "floor": result.get("部屋の階"),
    }
    if result.get("g_火災への備え") or result.get("h_持ち出し袋・靴"):  # 設備を置いたときだけ（従来の保存済み助言と要点を変えない）
        sig["fire"] = [result.get("g_火災への備え"), result.get("h_持ち出し袋・靴")]
    return hashlib.sha256(json.dumps(sig, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


@app.post("/api/advise")
async def advise_api(body: AdviseBody):
    from advise import FALLBACK_NOTICE, basic_advice, make_advice

    result = json.loads(json.dumps(body.result))
    result.setdefault("前提", {})["賃貸"] = body.rental
    if body.house_id:
        try:
            from hazard import summary
            hh = load_house(body.house_id)
            if hh.get("hazard"):
                result["家の場所のハザード"] = summary(hh["hazard"])
            if len(hh.get("floors", [])) == 1 and hh.get("room_floor"):
                result["部屋の階"] = f"{hh['room_floor']}階"
        except HTTPException:
            pass
    if body.stock:
        result["備蓄の日数"] = body.stock
    key = hashlib.sha256(json.dumps([result, body.rental], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    cache = CACHE / f"advice_{key}.json"
    sig = signature(result)
    if not body.live:
        if cache.exists():  # 同じ判定結果なら Gemini を呼ばない（無料枠の節約・デモの待ち時間短縮）
            return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
        if body.demo:  # 要点が同じ保存済みの助言（新しい順）
            for f in sorted(CACHE.glob("advice_*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
                a = json.loads(f.read_text(encoding="utf-8"))
                if a.get("sig") == sig and a.get("rental") == body.rental:
                    return {**a, "cached": True}
    if not os.environ.get("GEMINI_API_KEY") or body.demo:
        # デモモードでは Gemini を呼ばない（保存済みの助言がなければ定型文）
        return {"source": "fallback", "model": None,
                "notice": "デモモード：保存済みの助言がないため、基本の判定のみ表示しています" if body.demo else FALLBACK_NOTICE,
                "text": basic_advice(result, body.rental), "cached": False}
    advice = await run_in_threadpool(make_advice, result, body.rental)
    advice.pop("error", None)
    if advice["source"] == "gemini":
        cache.write_text(json.dumps({**advice, "sig": sig, "rental": body.rental}, ensure_ascii=False), encoding="utf-8")
    return {**advice, "cached": False}


@app.delete("/api/plan/{iid}/fixed")
def reset_plan(iid: str):
    (CACHE / f"{iid}_fixed.json").unlink(missing_ok=True)
    return {"ok": True}


app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")
app.mount("/photos", StaticFiles(directory=PHOTOS), name="photos")
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8765)))
