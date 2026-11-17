"""
複数階の家を、判定（judge.py）用に1枚の平面へ並べる

- 各階の画像を、1F の縮尺（px/m）にそろえて左から右へ並べる（階の間は 3m あける）
- 区画の名前に「1F:」「2F:」を付けて区別する（1階だけの家では付けない＝従来どおり）
- 階段は、上下の階の「階段」の部屋どうしを via="stairs" のつながりで結ぶ
- 判定結果の図形は、並べた平面の座標で返す。どの階のどこかは transforms で戻せる
"""

import hashlib
import json
import math
from pathlib import Path

from PIL import Image

GAP_M = 3.0


def box_px(box, w, h):
    ymin, xmin, ymax, xmax = box
    return xmin / 1000 * w, ymin / 1000 * h, xmax / 1000 * w, ymax / 1000 * h


def floor_ppm(items, scale, w, h):
    """階ごとの縮尺：基準の部屋の枠と面積から"""
    rooms = [it for it in items if it["type"] == "room"]
    ref = next((r for r in rooms if r["label"] == scale["room"]), None) or \
        next((r for r in rooms if scale["room"] in r["label"]), None)
    if not ref:
        raise ValueError(f"縮尺の基準の部屋「{scale['room']}」が見つかりません")
    x0, y0, x1, y1 = box_px(ref["box_2d"], w, h)
    return math.sqrt((x1 - x0) * (y1 - y0) / scale["area_m2"])


def compose(floors: list[dict], out_dir: Path) -> dict:
    """floors: [{"id": "1F", "image": Path, "items": [...], "connections": [...], "scale": {...}}]（下の階から）"""
    sizes = []
    for f in floors:
        with Image.open(f["image"]) as im:
            sizes.append(im.size)
    ppms = []
    for f, (w, h) in zip(floors, sizes):
        try:
            ppms.append(floor_ppm(f["items"], f["scale"], w, h) if f.get("scale") else None)
        except ValueError:
            if f is floors[0]:
                raise
            ppms.append(None)
    base_ppm = ppms[0]
    multi = len(floors) > 1
    pre = (lambda fid, label: f"{fid}:{label}") if multi else (lambda fid, label: label)

    transforms, ox = [], 0.0
    for f, (w, h), p in zip(floors, sizes, ppms):
        k = base_ppm / p if p else 1.0  # 縮尺が分からない階は 1F と同じとみなす
        transforms.append({"id": f["id"], "ox": round(ox, 2), "oy": 0.0, "k": round(k, 5), "w": w, "h": h})
        ox += w * k + GAP_M * base_ppm
    W = int(math.ceil(ox - GAP_M * base_ppm)) if multi else sizes[0][0]
    H = int(math.ceil(max(h * t["k"] for (w, h), t in zip(sizes, transforms))))

    if multi:
        key = hashlib.sha256(json.dumps([[str(f["image"]), t] for f, t in zip(floors, transforms)]).encode()).hexdigest()[:12]
        image = out_dir / f"combined_{key}.png"
        if not image.exists():
            canvas = Image.new("RGB", (W, H), "white")
            for f, t in zip(floors, transforms):
                with Image.open(f["image"]) as im:
                    im = im.convert("RGB")
                    canvas.paste(im.resize((round(t["w"] * t["k"]), round(t["h"] * t["k"]))), (round(t["ox"]), 0))
            canvas.save(image)
    else:
        image = floors[0]["image"]

    items, connections = [], []
    for f, t in zip(floors, transforms):
        for it in f["items"]:
            x0, y0, x1, y1 = box_px(it["box_2d"], t["w"], t["h"])
            cx0, cy0, cx1, cy1 = t["ox"] + x0 * t["k"], t["oy"] + y0 * t["k"], t["ox"] + x1 * t["k"], t["oy"] + y1 * t["k"]
            items.append({"label": pre(f["id"], it["label"]), "type": it["type"], "floor": f["id"],
                          "box_2d": [cy0 / H * 1000, cx0 / W * 1000, cy1 / H * 1000, cx1 / W * 1000]})
        for c in f.get("connections") or []:
            connections.append({**c, "from": pre(f["id"], c["from"]), "to": pre(f["id"], c["to"]),
                                "door_label": pre(f["id"], c["door_label"]) if c.get("door_label") else None})
    # 階段：隣り合う階の「階段」の部屋どうし
    stairs = []
    for a, b in zip(floors, floors[1:]):
        sa = next((it["label"] for it in a["items"] if it["type"] == "room" and "階段" in it["label"]), None)
        sb = next((it["label"] for it in b["items"] if it["type"] == "room" and "階段" in it["label"]), None)
        if sa and sb:
            connections.append({"from": pre(a["id"], sa), "to": pre(b["id"], sb), "via": "stairs", "door_label": None})
            stairs.append({"from_floor": a["id"], "from": sa, "to_floor": b["id"], "to": sb})
    return {
        "image": image, "width": W, "height": H, "items": items, "connections": connections or None,
        "scale_ref": {"room": pre(floors[0]["id"], floors[0]["scale"]["room"]), "area_m2": floors[0]["scale"]["area_m2"]},
        "transforms": transforms, "multi": multi, "prefix": pre, "stairs": stairs, "ppm": base_ppm,
    }


def to_combined(t: dict, x: float, y: float) -> tuple[float, float]:
    """階の画像の座標 → 並べた平面の座標（px）"""
    return t["ox"] + x * t["k"], t["oy"] + y * t["k"]
