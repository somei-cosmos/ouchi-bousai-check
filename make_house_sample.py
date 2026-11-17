"""
架空の2階建て一軒家（4LDK）の間取り図を描き、正解の区画 JSON も一緒に出力する（実在の図面は使わない）

  python make_house_sample.py
  → house_1f.png / house_2f.png（間取り図）
    house_1f_rooms.json / house_2f_rooms.json（正解の区画。0〜1000 正規化）
    house_1f_connections.json / house_2f_connections.json（階の中の部屋のつながり）
    house_meta.json（階の一覧・階段・縮尺）

寸法は日本の在来工法の 910mm モジュール（1マス = 0.91m）で設計し、1マス = 60px で描く。
"""

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw

from detect_rooms import load_font

BASE = Path(__file__).parent
M = 60                 # 1モジュール（0.91m）の px
MOD_M = 0.91
OX, OY = 50, 70        # 図面の原点（左上の余白）
W, H = OX * 2 + 9 * M, OY + 9 * M + 40
WALL = 6               # 間仕切り壁の太さ
OUTER = 9              # 外壁の太さ
INK = (30, 30, 30)

FLOORS = {
    "1F": {
        "rooms": [
            # label, 表示名, (x0, y0, x1, y1) モジュール, 床の種類
            ("浴室", "浴室", (0, 0, 2, 2), "tile"),
            ("洗面所", "洗面所", (2, 0, 4, 2), "tile"),
            ("トイレ", "トイレ", (4, 0, 5, 2), "tile"),
            ("和室6帖", "和室\n6帖", (5, 0, 9, 3), "tatami"),
            ("ホール", "ホール", (0, 2, 5, 3), "wood"),
            ("階段", "", (0, 3, 1, 7), "stairs"),
            ("廊下", "廊下", (1, 3, 3, 6), "wood"),
            ("玄関", "玄関", (1, 6, 3, 8), "entry"),
            ("収納", "収納", (0, 7, 1, 8), "plain"),
            ("LDK15帖", "LDK\n15帖", (3, 3, 9, 8), "wood"),
        ],
        "fixtures": [
            ("浴槽", (0.15, 0.15, 1.85, 1.05), "bath"),
            ("洗面台", (2.15, 0.12, 3.05, 0.75), "basin"),
            ("洗濯機置場", (3.12, 0.12, 3.88, 0.88), "washer"),
            ("便器", (4.22, 0.15, 4.78, 0.95), "toilet"),
            ("キッチン", (3.15, 3.12, 5.9, 3.82), "kitchen"),
            ("冷蔵庫置場", (6.0, 3.12, 6.8, 3.9), "fridge"),
            ("靴箱", (2.6, 6.08, 2.92, 7.92), "shoe"),
        ],
        # label, 向き(h=横の壁 / v=縦の壁), 壁の座標, 始点, 終点, 開く側(+1=右・下 / -1=左・上), 種類
        "doors": [
            ("ドア(浴室)", "v", 2, 0.4, 1.4, -1, "fold"),
            ("ドア(洗面所)", "h", 2, 2.2, 3.0, -1, "swing"),
            ("ドア(トイレ)", "h", 2, 4.1, 4.9, -1, "swing"),
            ("ドア(和室)", "v", 5, 2.08, 2.92, +1, "swing"),
            ("襖(和室)", "h", 3, 5.5, 8.5, -1, "slide"),
            ("ドア(LDK)", "v", 3, 3.6, 4.6, +1, "swing"),
            ("戸(収納)", "v", 1, 7.15, 7.85, -1, "swing"),
            ("玄関ドア", "h", 8, 1.2, 2.2, +1, "swing"),
        ],
        "openings": [("玄関", "廊下", "h", 6, 1.0, 2.6), ("廊下", "ホール", "h", 3, 1.0, 3.0), ("階段", "廊下", "v", 1, 4.9, 5.9)],
        "windows": [
            ("掃き出し窓(LDK)", "h", 8, 4.2, 8.2),
            ("窓(和室)", "v", 9, 0.6, 2.4),
            ("窓(浴室)", "h", 0, 0.5, 1.5),
        ],
        "stairs": {"rect": (0, 3, 1, 7), "dir": "up", "text": "上"},
    },
    "2F": {
        "rooms": [
            ("洋室6帖(北西)", "洋室\n6帖", (0, 0, 4, 3), "wood"),
            ("CL", "CL", (4, 0, 5, 3), "plain"),
            ("洋室6帖(北東)", "洋室\n6帖", (5, 0, 9, 3), "wood"),
            ("ホール", "ホール", (1, 3, 9, 4), "wood"),
            ("階段", "", (0, 3, 1, 7), "stairs"),
            ("トイレ", "トイレ", (1, 4, 2, 6), "tile"),
            ("収納", "収納", (2, 4, 3, 6), "plain"),
            ("納戸", "納戸", (1, 6, 3, 8), "plain"),
            ("主寝室8帖", "主寝室\n8帖", (3, 4, 7, 8), "wood"),
            ("WIC", "WIC", (7, 4, 9, 8), "plain"),
            ("バルコニー", "バルコニー", (3, 8, 9, 9), "balcony"),
        ],
        "fixtures": [
            ("便器", (1.22, 4.15, 1.78, 4.95), "toilet"),
        ],
        "doors": [
            ("ドア(洋室北西)", "h", 3, 2.2, 3.0, -1, "swing"),
            ("ドア(洋室北東)", "h", 3, 6.0, 6.8, -1, "swing"),
            ("折れ戸(CL)", "v", 4, 0.4, 2.6, -1, "fold"),
            ("ドア(トイレ)", "h", 4, 1.1, 1.9, +1, "swing"),
            ("戸(収納)", "h", 4, 2.1, 2.9, +1, "swing"),
            ("ドア(主寝室)", "h", 4, 5.6, 6.5, +1, "swing"),
            ("ドア(WIC)", "v", 7, 4.4, 5.2, +1, "swing"),
            ("戸(納戸)", "v", 3, 6.6, 7.4, -1, "swing"),
        ],
        "openings": [("階段", "ホール", "v", 1, 3, 4)],
        "windows": [
            ("掃き出し窓(主寝室)", "h", 8, 3.6, 6.4),
            ("窓(洋室北西)", "h", 0, 1.0, 3.0),
            ("窓(洋室北東)", "h", 0, 6.0, 8.0),
        ],
        "stairs": {"rect": (0, 3, 1, 7), "dir": "down", "text": "下"},
    },
}

# 窓・ドアのつながり（部屋の外に出るだけのもの＝玄関ドア・外の窓は含めない）
CONNECTIONS = {
    "1F": [
        ("玄関", "廊下", "opening", None), ("廊下", "ホール", "opening", None), ("階段", "廊下", "opening", None),
        ("ホール", "洗面所", "door", "ドア(洗面所)"), ("洗面所", "浴室", "door", "ドア(浴室)"),
        ("ホール", "トイレ", "door", "ドア(トイレ)"), ("ホール", "和室6帖", "door", "ドア(和室)"),
        ("LDK15帖", "和室6帖", "door", "襖(和室)"), ("廊下", "LDK15帖", "door", "ドア(LDK)"),
        ("玄関", "収納", "door", "戸(収納)"),
    ],
    "2F": [
        ("階段", "ホール", "opening", None),
        ("ホール", "洋室6帖(北西)", "door", "ドア(洋室北西)"), ("ホール", "洋室6帖(北東)", "door", "ドア(洋室北東)"),
        ("洋室6帖(北西)", "CL", "door", "折れ戸(CL)"), ("ホール", "トイレ", "door", "ドア(トイレ)"),
        ("ホール", "収納", "door", "戸(収納)"), ("ホール", "主寝室8帖", "door", "ドア(主寝室)"),
        ("主寝室8帖", "WIC", "door", "ドア(WIC)"), ("主寝室8帖", "納戸", "door", "戸(納戸)"),
        ("主寝室8帖", "バルコニー", "window", "掃き出し窓(主寝室)"),
    ],
}

FILL = {
    "wood": (250, 243, 228), "tatami": (236, 242, 220), "tile": (236, 242, 248), "entry": (238, 238, 238),
    "plain": (255, 255, 255), "stairs": (255, 255, 255), "balcony": (242, 242, 242),
}


def P(x, y):
    return OX + x * M, OY + y * M


def norm(box_px):
    x0, y0, x1, y1 = box_px
    return [round(y0 / H * 1000), round(x0 / W * 1000), round(y1 / H * 1000), round(x1 / W * 1000)]


def draw_floor(fid: str, spec: dict):
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    items = []

    # 床
    for label, _, (x0, y0, x1, y1), kind in spec["rooms"]:
        a, b = P(x0, y0), P(x1, y1)
        d.rectangle([a, b], fill=FILL[kind])
        if kind == "tatami":  # 畳の目地
            for k in range(1, int((x1 - x0) * 2)):
                xx = a[0] + k * M / 2
                d.line([(xx, a[1]), (xx, b[1])], fill=(205, 215, 185), width=1)
            d.line([(a[0], (a[1] + b[1]) / 2), (b[0], (a[1] + b[1]) / 2)], fill=(205, 215, 185), width=1)
        if kind == "tile":
            for k in range(1, int((x1 - x0) * 4)):
                d.line([(a[0] + k * M / 4, a[1]), (a[0] + k * M / 4, b[1])], fill=(222, 230, 240), width=1)
            for k in range(1, int((y1 - y0) * 4)):
                d.line([(a[0], a[1] + k * M / 4), (b[0], a[1] + k * M / 4)], fill=(222, 230, 240), width=1)
        if kind == "balcony":
            for k in range(0, int((x1 - x0) * 6)):
                xx = a[0] + k * M / 6
                d.line([(xx, a[1]), (xx + 10, b[1])], fill=(215, 215, 215), width=1)
        items.append({"label": label, "type": "room", "box_2d": norm((*a, *b))})

    # 階段（踏み板と矢印）
    st = spec["stairs"]
    x0, y0, x1, y1 = st["rect"]
    a, b = P(x0, y0), P(x1, y1)
    steps = 14
    for k in range(1, steps):
        yy = a[1] + (b[1] - a[1]) * k / steps
        d.line([(a[0], yy), (b[0], yy)], fill=(120, 120, 120), width=1)
    cx = (a[0] + b[0]) / 2
    ys, ye = (b[1] - 12, a[1] + 14) if st["dir"] == "up" else (a[1] + 14, b[1] - 12)
    d.line([(cx, ys), (cx, ye)], fill=INK, width=2)
    sgn = -1 if ye < ys else 1
    d.polygon([(cx, ye + sgn * 2), (cx - 7, ye - sgn * 10), (cx + 7, ye - sgn * 10)], fill=INK)
    f = load_font(15)
    tb = d.textbbox((0, 0), st["text"], font=f)
    d.rectangle([cx - 10, ys - 10 + sgn * 0, cx + 10, ys + 12], fill="white")
    d.text((cx - (tb[2] - tb[0]) / 2, ys - 9), st["text"], fill=INK, font=f)

    # 設備
    for label, (x0, y0, x1, y1), kind in spec["fixtures"]:
        a, b = P(x0, y0), P(x1, y1)
        box = [a, b]
        if kind == "bath":
            d.rounded_rectangle(box, radius=10, outline=INK, width=2, fill="white")
            d.rounded_rectangle([a[0] + 6, a[1] + 6, b[0] - 6, b[1] - 6], radius=8, outline=(120, 120, 120), width=1)
        elif kind == "basin":
            d.rectangle(box, outline=INK, width=2, fill="white")
            cxx, cyy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 3
            d.ellipse([cxx - 12, cyy - 8, cxx + 12, cyy + 8], outline=INK, width=1)
        elif kind == "washer":
            d.rectangle(box, outline=INK, width=1)
            d.line([a, b], fill=(140, 140, 140), width=1)
            d.line([(a[0], b[1]), (b[0], a[1])], fill=(140, 140, 140), width=1)
        elif kind == "toilet":
            cxx = (a[0] + b[0]) / 2
            d.rectangle([a[0] + 4, a[1], b[0] - 4, a[1] + 12], outline=INK, width=2, fill="white")
            d.ellipse([a[0] + 2, a[1] + 14, b[0] - 2, b[1]], outline=INK, width=2, fill="white")
        elif kind == "kitchen":
            d.rectangle(box, outline=INK, width=2, fill="white")
            sx = a[0] + 30
            d.rounded_rectangle([sx, a[1] + 8, sx + 44, b[1] - 8], radius=4, outline=INK, width=1)
            for k in range(2):
                bx = b[0] - 50 + k * 24
                d.ellipse([bx - 8, (a[1] + b[1]) / 2 - 8, bx + 8, (a[1] + b[1]) / 2 + 8], outline=INK, width=1)
        elif kind == "fridge":
            d.rectangle(box, outline=INK, width=1)
            ff = load_font(12)
            d.text((a[0] + 8, a[1] + 14), "冷蔵庫", fill=(90, 90, 90), font=ff)
        elif kind == "shoe":
            d.rectangle(box, outline=INK, width=1, fill="white")
            d.line([a, b], fill=(140, 140, 140), width=1)
        items.append({"label": label, "type": "fixture", "box_2d": norm((*a, *b))})

    # 壁（部屋ごとの外周。重なった所は1本の壁になる）。バルコニーは手すり（細い二重線）
    for label, _, (x0, y0, x1, y1), kind in spec["rooms"]:
        a, b = P(x0, y0), P(x1, y1)
        if kind == "balcony":
            d.rectangle([a, b], outline=INK, width=2)
            d.rectangle([a[0] + 5, a[1] + 5, b[0] - 5, b[1] - 5], outline=(110, 110, 110), width=1)
            continue
        d.rectangle([a[0] - WALL / 2, a[1] - WALL / 2, b[0] + WALL / 2, b[1] + WALL / 2], outline=INK, width=WALL)
    # 外壁を太く（バルコニー以外の部屋の外周）
    solid = [r for r in spec["rooms"] if r[3] != "balcony"]
    for label, _, (x0, y0, x1, y1), kind in solid:
        for (ex0, ey0, ex1, ey1) in [(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)]:
            # その辺の外側に別の部屋があるか（辺の中点の少し外側で判定）
            mx, my = (ex0 + ex1) / 2, (ey0 + ey1) / 2
            out = (mx, my - 0.05) if ey0 == ey1 == y0 else (mx, my + 0.05) if ey0 == ey1 == y1 else \
                  (mx - 0.05, my) if ex0 == ex1 == x0 else (mx + 0.05, my)
            if any(r[2][0] < out[0] < r[2][2] and r[2][1] < out[1] < r[2][3] for r in solid):
                continue
            a, b = P(ex0, ey0), P(ex1, ey1)
            d.line([a, b], fill=INK, width=OUTER)

    def gap(orient, c, s, e, fill="white"):
        """壁に開口をあける"""
        if orient == "h":
            a, b = P(s, c), P(e, c)
            d.rectangle([a[0] + 1, a[1] - OUTER / 2 - 1, b[0] - 1, a[1] + OUTER / 2 + 1], fill=fill)
        else:
            a, b = P(c, s), P(c, e)
            d.rectangle([a[0] - OUTER / 2 - 1, a[1] + 1, a[0] + OUTER / 2 + 1, b[1] - 1], fill=fill)

    def floor_fill_at(x, y):
        for _, _, (x0, y0, x1, y1), kind in spec["rooms"]:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return FILL[kind]
        return (255, 255, 255)

    # ひと続きの境界（壁を取り除く）
    for _, _, orient, c, s, e in spec["openings"]:
        mid = (c, (s + e) / 2) if orient == "v" else ((s + e) / 2, c)
        gap(orient, c, s + 0.05, e - 0.05, fill=floor_fill_at(mid[0] + 0.1, mid[1] + 0.1))
        # 境界を示す細い線（見切り）
        if orient == "h":
            d.line([P(s + 0.05, c), P(e - 0.05, c)], fill=(170, 170, 170), width=1)
        else:
            d.line([P(c, s + 0.05), P(c, e - 0.05)], fill=(170, 170, 170), width=1)

    # 窓
    for label, orient, c, s, e in spec["windows"]:
        gap(orient, c, s, e)
        if orient == "h":
            a, b = P(s, c), P(e, c)
            for off in (-3, 0, 3):
                d.line([(a[0], a[1] + off), (b[0], b[1] + off)], fill=INK, width=1)
            d.line([(a[0], a[1] - 5), (a[0], a[1] + 5)], fill=INK, width=2)
            d.line([(b[0], b[1] - 5), (b[0], b[1] + 5)], fill=INK, width=2)
            box = (a[0], a[1] - 6, b[0], b[1] + 6)
        else:
            a, b = P(c, s), P(c, e)
            for off in (-3, 0, 3):
                d.line([(a[0] + off, a[1]), (b[0] + off, b[1])], fill=INK, width=1)
            d.line([(a[0] - 5, a[1]), (a[0] + 5, a[1])], fill=INK, width=2)
            d.line([(b[0] - 5, b[1]), (b[0] + 5, b[1])], fill=INK, width=2)
            box = (a[0] - 6, a[1], b[0] + 6, b[1])
        items.append({"label": label, "type": "window", "box_2d": norm(box)})

    # ドア
    for label, orient, c, s, e, side, kind in spec["doors"]:
        gap(orient, c, s, e, fill=floor_fill_at(*(((s + e) / 2, c + side * 0.1) if orient == "h" else (c + side * 0.1, (s + e) / 2))))
        L = (e - s) * M
        if orient == "h":
            hinge = P(s, c)
            far = P(e, c)
        else:
            hinge = P(c, s)
            far = P(c, e)
        if kind == "swing":
            if orient == "h":
                leaf_end = (hinge[0], hinge[1] + side * L)
                box = (hinge[0], min(hinge[1], leaf_end[1]), far[0], max(hinge[1], leaf_end[1]))
                start, end = (0, 90) if side > 0 else (270, 360)
            else:
                leaf_end = (hinge[0] + side * L, hinge[1])
                box = (min(hinge[0], leaf_end[0]), hinge[1], max(hinge[0], leaf_end[0]), far[1])
                start, end = (0, 90) if side > 0 else (90, 180)
            d.line([hinge, leaf_end], fill=INK, width=2)
            d.arc([hinge[0] - L, hinge[1] - L, hinge[0] + L, hinge[1] + L], start, end, fill=(90, 90, 90), width=1)
        elif kind == "slide":
            if orient == "h":
                half = (far[0] - hinge[0]) / 2
                d.rectangle([hinge[0], hinge[1] - 4, hinge[0] + half + 6, hinge[1] - 1], outline=INK, width=1, fill="white")
                d.rectangle([hinge[0] + half - 6, hinge[1] + 1, far[0], hinge[1] + 4], outline=INK, width=1, fill="white")
                box = (hinge[0], hinge[1] - 7, far[0], hinge[1] + 7)
            else:
                half = (far[1] - hinge[1]) / 2
                d.rectangle([hinge[0] - 4, hinge[1], hinge[0] - 1, hinge[1] + half + 6], outline=INK, width=1, fill="white")
                d.rectangle([hinge[0] + 1, hinge[1] + half - 6, hinge[0] + 4, far[1]], outline=INK, width=1, fill="white")
                box = (hinge[0] - 7, hinge[1], hinge[0] + 7, far[1])
        else:  # fold（折れ戸）
            n = 2 if (e - s) < 1.5 else 4
            seg = L / n
            pts = []
            for k in range(n + 1):
                along = k * seg
                off = side * (seg * 0.55 if k % 2 else 0)
                pts.append((hinge[0] + along, hinge[1] + off) if orient == "h" else (hinge[0] + off, hinge[1] + along))
            d.line(pts, fill=INK, width=2)
            depth = seg * 0.6
            box = (hinge[0], min(hinge[1], hinge[1] + side * depth), far[0], max(hinge[1], hinge[1] + side * depth)) if orient == "h" \
                else (min(hinge[0], hinge[0] + side * depth), hinge[1], max(hinge[0], hinge[0] + side * depth), far[1])
        items.append({"label": label, "type": "door", "box_2d": norm(box)})

    # 部屋名
    font = load_font(17)
    small = load_font(14)
    for label, text, (x0, y0, x1, y1), kind in spec["rooms"]:
        if not text:
            continue
        a, b = P(x0, y0), P(x1, y1)
        fnt = font if (x1 - x0) * (y1 - y0) >= 6 else small
        lines = text.split("\n")
        lh = fnt.size + 4
        cy = (a[1] + b[1]) / 2 - lh * len(lines) / 2
        if label == "LDK15帖":
            cy += 22  # キッチンを避ける
        for i, line in enumerate(lines):
            tb = d.textbbox((0, 0), line, font=fnt)
            d.text(((a[0] + b[0]) / 2 - (tb[2] - tb[0]) / 2, cy + i * lh - tb[1]), line, fill=INK, font=fnt)

    # 階の名前と方位
    title = load_font(30)
    d.text((OX, 14), fid, fill=INK, font=title)
    nx, ny = W - 42, 34
    d.polygon([(nx, ny - 20), (nx - 8, ny + 6), (nx, ny), (nx + 8, ny + 6)], fill=INK)
    d.text((nx - 6, ny + 6), "N", fill=INK, font=load_font(13))
    return img, items


def main():
    meta = {"name": "サンプルの一軒家（2階建て 4LDK）", "floors": [], "stairs": []}
    for fid, spec in FLOORS.items():
        img, items = draw_floor(fid, spec)
        stem = f"house_{fid.lower()}"
        img.save(BASE / f"{stem}.png")
        (BASE / f"{stem}_rooms.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        conns = [{"from": a, "to": b, "via": v, "door_label": dl} for a, b, v, dl in CONNECTIONS[fid]]
        (BASE / f"{stem}_connections.json").write_text(json.dumps(conns, ensure_ascii=False, indent=2), encoding="utf-8")
        # 縮尺の基準：1F は LDK、2F は主寝室（面積はモジュールから計算）
        ref = "LDK15帖" if fid == "1F" else "主寝室8帖"
        r = next(x for x in spec["rooms"] if x[0] == ref)[2]
        area = round((r[2] - r[0]) * (r[3] - r[1]) * MOD_M * MOD_M, 3)
        meta["floors"].append({"id": fid, "image": f"{stem}.png", "rooms_json": f"{stem}_rooms.json",
                               "connections_json": f"{stem}_connections.json",
                               "scale_hint": {"room": ref, "area_m2": area}})
        print(f"{fid}: {stem}.png  区画 {len(items)} 件  つながり {len(conns)} 件  縮尺の基準 {ref} {area}m²  "
              f"（{M / MOD_M:.2f} px/m）")
    meta["stairs"] = [{"from_floor": "1F", "from": "階段", "to_floor": "2F", "to": "階段"}]
    (BASE / "house_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
