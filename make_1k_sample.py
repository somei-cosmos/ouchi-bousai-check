"""
撮影用サンプルの 1K の間取り図を描き、正解の区画 JSON とつながりも一緒に出力する（実在の図面の画像は使わない）

  python make_1k_sample.py
  → sample_1k.png（間取り図）
    sample_1k_rooms.json（正解の区画。0〜1000 正規化、box_2d = [ymin, xmin, ymax, xmax]）
    sample_1k_connections.json（部屋のつながり）

構成は文章で受け取ったもの（上が北。玄関の列 → キッチンの列 → 洋室 → バルコニー の縦長）から、
make_house_sample.py と同じ方法（寸法から描き、描いた座標をそのまま正解にする）で作る。
見た目は日本の不動産の間取り図（黒い壁・フローリングの色・建具の記号・「洋室 6.2帖」の表記）に寄せる。

寸法は m で持ち、PX px/m で描く。区画の枠は壁の中心線で、隣り合う部屋の枠は接する。
・室内の横幅 3.2m。洋室 3.2m × 3.125m = 10.0m²（6.2帖）を縮尺の基準にする
・北端の行（奥行き 1.0m）：MB 0.5m・玄関の土間 0.9m・上がり框の先の床 0.6m（北側に靴箱 SB）。
  その東の 1.2m は住戸の外（外壁のへこみ。共用廊下とひと続きで、区画には入れない）
・キッチンの列（奥行き 3.4m）：東半分の WC・UB・CL は、文章の寸法の合計（2.8m）との差を壁の厚みとして少しずつ広げた
・玄関ドアの外は共用廊下（消火器を置く場所。部屋の外は歩けない扱いのため、区画として入れる）
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw

from detect_rooms import load_font

BASE = Path(__file__).parent
PX = 110                    # 1m の px
OX, OY = 70, 190            # 室内の北西の角（x=0, y=0）の位置
WIDTH_M = 3.2
Y_ROOM = (4.4, 7.525)       # 洋室の北端・南端
Y_BAL = (7.525, 8.425)      # バルコニー
Y_COR = (-1.0, 0.0)         # 共用廊下
X_NOTCH = 2.0               # 玄関の列の東端（ここから東は外壁のへこみ＝住戸の外）
W = OX * 2 + int(WIDTH_M * PX)
H = OY + int(Y_BAL[1] * PX) + 60
OUTER = 16                  # 外壁の太さ (px)
PART = 9                    # 間仕切り壁の太さ (px)
INK = (25, 25, 25)

# 区画：label, 表示名, (x0, y0, x1, y1) m, 床の種類
ROOMS = [
    ("共用廊下", "共用廊下", (0.0, Y_COR[0], WIDTH_M, Y_COR[1]), "corridor"),
    ("MB", "MB", (0.0, 0.0, 0.5, 1.0), "plain"),
    ("玄関", "玄関", (0.5, 0.0, X_NOTCH, 1.0), "wood"),   # 土間（0.5〜1.4）＋上がり框の先の床（北側に靴箱）
    ("K", "K", (0.0, 1.0, 1.6, 4.4), "wood"),
    ("WC", "WC", (1.6, 1.0, WIDTH_M, 1.9), "tile"),
    ("UB", "UB", (1.6, 1.9, WIDTH_M, 3.5), "tile"),
    ("CL", "CL", (2.0, 3.5, WIDTH_M, 4.4), "plain"),
    ("洋室6.2帖", "洋室\n6.2帖", (0.0, Y_ROOM[0], WIDTH_M, Y_ROOM[1]), "wood"),
    ("バルコニー", "バルコニー", (0.0, Y_BAL[0], WIDTH_M, Y_BAL[1]), "balcony"),
]
DOMA = (0.5, 0.0, 1.4, 1.0)     # 玄関の土間（見た目だけ。区画は「玄関」）

# 設備：label, (x0, y0, x1, y1) m, 種類
FIXTURES = [
    ("靴箱", (1.44, 0.04, X_NOTCH - 0.04, 0.42), "shoe"),
    ("洗濯機置場", (0.04, 1.04, 0.66, 1.66), "washer"),
    ("冷蔵庫置場", (0.04, 1.70, 0.66, 2.32), "fridge"),
    ("シンク・コンロ", (0.04, 2.34, 0.66, 3.84), "kitchen"),
    ("便器", (2.62, 1.18, 3.16, 1.72), "toilet"),
    ("浴槽", (2.40, 1.96, 3.16, 3.44), "bath"),
    ("柱", (2.95, 7.275, WIDTH_M, Y_ROOM[1]), "pillar"),
]

# 建具：label, 向き(h=横の壁 / v=縦の壁), 壁の座標 m, 始点, 終点, 開く側(+1=東・南 / -1=西・北), 種類, 吊り元(s/e)
DOORS = [
    ("玄関ドア", "h", 0.0, 0.55, 1.35, -1, "swing", "e"),
    ("扉(MB)", "h", 0.0, 0.06, 0.44, -1, "swing", "s"),
    ("ドア(WC)", "v", 1.6, 1.15, 1.75, -1, "swing", "s"),
    ("折れ戸(UB)", "v", 1.6, 2.15, 2.85, +1, "fold", "s"),
    ("ドア(洋室)", "h", Y_ROOM[0], 0.72, 1.48, +1, "swing", "s"),
    ("折れ戸(CL)", "h", Y_ROOM[0], 2.06, 3.14, +1, "fold", "s"),
]
OPENINGS = [("玄関", "K", "h", 1.0, 0.5, 1.6)]   # 玄関と K はひと続き（ドアなし）
WINDOWS = [("掃き出し窓", "h", Y_ROOM[1], 0.35, 2.85)]

CONNECTIONS = [
    ("共用廊下", "玄関", "door", "玄関ドア"),
    ("共用廊下", "MB", "door", "扉(MB)"),
    ("玄関", "K", "opening", None),
    ("K", "WC", "door", "ドア(WC)"),
    ("K", "UB", "door", "折れ戸(UB)"),
    ("K", "洋室6.2帖", "door", "ドア(洋室)"),
    ("洋室6.2帖", "CL", "door", "折れ戸(CL)"),
    ("洋室6.2帖", "バルコニー", "window", "掃き出し窓"),
]
SCALE = {"room": "洋室6.2帖", "area_m2": round(WIDTH_M * (Y_ROOM[1] - Y_ROOM[0]), 3)}

FLOOR = {"wood": (247, 236, 214), "tile": (232, 240, 247), "plain": (255, 255, 255),
         "balcony": (238, 238, 238), "corridor": (243, 243, 243), "doma": (226, 226, 226)}


def P(x, y):
    return OX + x * PX, OY + y * PX


def norm(x0, y0, x1, y1):
    return [round(y0 / H * 1000), round(x0 / W * 1000), round(y1 / H * 1000), round(x1 / W * 1000)]


def box_m(r):
    (ax, ay), (bx, by) = P(r[0], r[1]), P(r[2], r[3])
    return ax, ay, bx, by


def text_center(d, xy, text, font, fill=INK):
    lines = text.split("\n")
    lh = font.size + 4
    y = xy[1] - lh * len(lines) / 2
    for i, line in enumerate(lines):
        tb = d.textbbox((0, 0), line, font=font)
        d.text((xy[0] - (tb[2] - tb[0]) / 2, y + i * lh - tb[1]), line, fill=fill, font=font)


def draw():
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    items = []

    # 共用廊下（建物の外。薄い灰色、北側は開いている）
    cx0, cy0, cx1, cy1 = box_m(ROOMS[0][2])
    d.rectangle([cx0 - 30, cy0, cx1 + 30, cy1], fill=FLOOR["corridor"])
    for k in range(0, int((cx1 - cx0 + 60) / 14) + 1):  # 床の目地
        xx = cx0 - 30 + k * 14
        d.line([(xx, cy0), (xx, cy1)], fill=(230, 230, 230), width=1)

    # 建物の外形を黒く塗り、部屋の床を内側に塗る（残った所が壁になる）
    bx0, by0 = P(0, 0)
    bx1, by1 = P(WIDTH_M, Y_ROOM[1])
    d.rectangle([bx0 - OUTER / 2, by0 - OUTER / 2, bx1 + OUTER / 2, by1 + OUTER / 2], fill=INK)
    for label, _, r, kind in ROOMS:
        if kind in ("corridor", "balcony"):
            continue
        ax, ay, bx, by = box_m(r)
        # 外周に接する辺は外壁の内側、部屋どうしの辺は間仕切りの半分だけ内側
        ins = lambda v, edge: OUTER / 2 if edge else PART / 2  # noqa: E731
        x0 = ax + ins(ax, r[0] == 0.0)
        y0 = ay + ins(ay, r[1] == 0.0)
        x1 = bx - ins(bx, r[2] == WIDTH_M)
        y1 = by - ins(by, r[3] == Y_ROOM[1])
        d.rectangle([x0, y0, x1, y1], fill=FLOOR[kind])
        if kind == "wood":  # フローリングの目地（縦張り）
            k = x0 + 18
            while k < x1:
                d.line([(k, y0), (k, y1)], fill=(232, 218, 190), width=1)
                k += 18
        if kind == "tile":
            k = x0 + 16
            while k < x1:
                d.line([(k, y0), (k, y1)], fill=(214, 226, 238), width=1)
                k += 16
            k = y0 + 16
            while k < y1:
                d.line([(x0, k), (x1, k)], fill=(214, 226, 238), width=1)
                k += 16
        items.append({"label": label, "type": "room", "box_2d": norm(ax, ay, bx, by)})
    # 外壁のへこみ（玄関の列の東 1.2m）：共用廊下の床で抜く（外壁は玄関の東・WC の北に回る）
    nx0 = P(X_NOTCH, 0)[0] + OUTER / 2
    ny1 = P(0, 1.0)[1] - OUTER / 2
    d.rectangle([nx0, cy0, cx1 + 30, ny1], fill=FLOOR["corridor"])
    for k in range(0, int((cx1 + 30 - nx0) / 14) + 1):  # 床の目地（共用廊下と同じ）
        xx = cx1 + 30 - k * 14
        d.line([(xx, cy0), (xx, ny1)], fill=(230, 230, 230), width=1)

    # 東半分の UB と CL の間の残り（PS・壁の厚み）は斜線
    px0, py0, px1, py1 = [int(v) for v in box_m((1.6, 3.5, 2.0, 4.4))]
    hatch = Image.new("RGB", (px1 - px0 - PART, py1 - py0 - PART), (205, 205, 205))
    hd = ImageDraw.Draw(hatch)
    for k in range(-hatch.width, hatch.height, 9):
        hd.line([(0, k + hatch.width), (hatch.width, k)], fill=(120, 120, 120), width=1)
    img.paste(hatch, (px0 + PART // 2, py0 + PART // 2))
    text_center(d, ((px0 + px1) / 2, (py0 + py1) / 2), "PS", load_font(12))

    # 玄関の土間（灰色のタイル）と上がり框の線
    ax, ay, bx, by = box_m(DOMA)
    d.rectangle([ax + PART / 2, ay + OUTER / 2, bx, by - 1], fill=FLOOR["doma"])
    k = ay + OUTER / 2 + 20
    while k < by:
        d.line([(ax + PART / 2, k), (bx, k)], fill=(205, 205, 205), width=1)
        k += 20
    k = ax + PART / 2 + 20
    while k < bx:
        d.line([(k, ay + OUTER / 2), (k, by)], fill=(205, 205, 205), width=1)
        k += 20
    d.line([(bx, ay + OUTER / 2), (bx, by)], fill=INK, width=3)

    # バルコニー（手すりの二重線と床の斜線）
    ax, ay, bx, by = box_m(ROOMS[-1][2])
    d.rectangle([ax, ay, bx, by], fill=FLOOR["balcony"])
    for k in range(0, int((bx - ax) / 12) + 1):
        xx = ax + k * 12
        d.line([(xx, ay + 4), (xx + 12, by - 4)], fill=(215, 215, 215), width=1)
    d.line([(ax - OUTER / 2, ay), (ax - OUTER / 2, by)], fill=INK, width=4)
    d.line([(bx + OUTER / 2, ay), (bx + OUTER / 2, by)], fill=INK, width=4)
    d.rectangle([ax - OUTER / 2, by - 6, bx + OUTER / 2, by], outline=INK, width=2, fill="white")
    items.append({"label": "バルコニー", "type": "room", "box_2d": norm(ax, ay, bx, by)})
    items.append({"label": "共用廊下", "type": "room", "box_2d": norm(cx0, cy0, cx1, cy1)})

    # ひと続きの境界（玄関 → K）：壁を取り除き、細い見切りの線
    for _, _, orient, c, s, e in OPENINGS:
        a = P(s, c)
        b = P(e, c)
        d.rectangle([a[0] + PART / 2, a[1] - PART / 2 - 1, b[0] - PART / 2, a[1] + PART / 2 + 1], fill=FLOOR["wood"])
        d.line([(a[0] + PART / 2, a[1]), (b[0] - PART / 2, a[1])], fill=(170, 160, 140), width=1)
        # 土間の部分は土間の色に戻す（上がり框より西）
        dx = P(DOMA[2], 0)[0]
        d.rectangle([a[0] + PART / 2, a[1] - PART / 2 - 1, dx - 1, a[1] - 1], fill=FLOOR["doma"])

    # 設備
    small = load_font(13)
    for label, r, kind in FIXTURES:
        ax, ay, bx, by = box_m(r)
        if kind == "shoe":
            d.rectangle([ax, ay, bx, by], outline=INK, width=2, fill="white")
            d.line([(ax, by), (bx, ay)], fill=(130, 130, 130), width=1)
            text_center(d, ((ax + bx) / 2, by + 12), "SB", small)
        elif kind == "washer":
            d.rectangle([ax, ay, bx, by], outline=INK, width=1, fill="white")
            d.rounded_rectangle([ax + 6, ay + 6, bx - 6, by - 6], radius=8, outline=(120, 120, 120), width=1)
            text_center(d, ((ax + bx) / 2, (ay + by) / 2), "洗", load_font(18))
        elif kind == "fridge":
            d.rectangle([ax, ay, bx, by], outline=INK, width=1, fill="white")
            text_center(d, ((ax + bx) / 2, (ay + by) / 2), "冷", load_font(18))
        elif kind == "kitchen":
            d.rectangle([ax, ay, bx, by], outline=INK, width=2, fill="white")
            # シンク（北寄り）とコンロ2口（南寄り）
            d.rounded_rectangle([ax + 10, ay + 22, bx - 10, ay + 82], radius=6, outline=INK, width=1)
            d.ellipse([(ax + bx) / 2 - 4, ay + 48, (ax + bx) / 2 + 4, ay + 56], outline=INK, width=1)
            for k in range(2):
                cy = by - 30 - k * 34
                d.ellipse([(ax + bx) / 2 - 12, cy - 12, (ax + bx) / 2 + 12, cy + 12], outline=INK, width=1)
                d.ellipse([(ax + bx) / 2 - 5, cy - 5, (ax + bx) / 2 + 5, cy + 5], outline=INK, width=1)
        elif kind == "toilet":  # 東の壁に付いて、西を向く
            d.rectangle([bx - 14, ay + 8, bx, by - 8], outline=INK, width=2, fill="white")
            d.ellipse([ax, ay + 10, bx - 12, by - 10], outline=INK, width=2, fill="white")
        elif kind == "bath":
            d.rounded_rectangle([ax, ay, bx, by], radius=12, outline=INK, width=2, fill="white")
            d.rounded_rectangle([ax + 7, ay + 7, bx - 7, by - 7], radius=10, outline=(120, 120, 120), width=1)
        elif kind == "pillar":
            d.rectangle([ax, ay, bx + OUTER / 2, by + OUTER / 2], fill=INK)
        items.append({"label": label, "type": "fixture", "box_2d": norm(ax, ay, bx, by)})

    # CL のハンガーパイプ（破線）
    ax, ay, bx, by = box_m((2.0, 3.5, WIDTH_M, 4.4))
    yy = (ay + by) / 2
    xx = ax + 12
    while xx < bx - 12:
        d.line([(xx, yy), (min(xx + 8, bx - 12), yy)], fill=(110, 110, 110), width=2)
        xx += 14

    def clear(orient, c, s, e, fill):
        """壁に開口をあける"""
        if orient == "h":
            a, b = P(s, c), P(e, c)
            d.rectangle([a[0], a[1] - OUTER / 2 - 1, b[0], a[1] + OUTER / 2 + 1], fill=fill)
        else:
            a, b = P(c, s), P(c, e)
            d.rectangle([a[0] - OUTER / 2 - 1, a[1], a[0] + OUTER / 2 + 1, b[1]], fill=fill)

    def floor_at(x, y):
        if DOMA[0] <= x <= DOMA[2] and DOMA[1] <= y <= DOMA[3]:
            return FLOOR["doma"]
        for _, _, r, kind in ROOMS:
            if r[0] <= x <= r[2] and r[1] <= y <= r[3]:
                return FLOOR[kind]
        return (255, 255, 255)

    # 窓（掃き出し窓：引き違いの2枚）
    for label, orient, c, s, e in WINDOWS:
        clear(orient, c, s, e, "white")
        a, b = P(s, c), P(e, c)
        mid = (a[0] + b[0]) / 2
        d.line([(a[0], a[1] - OUTER / 2), (a[0], a[1] + OUTER / 2)], fill=INK, width=3)
        d.line([(b[0], b[1] - OUTER / 2), (b[0], b[1] + OUTER / 2)], fill=INK, width=3)
        d.rectangle([a[0], a[1] - 5, mid + 8, a[1] - 1], outline=INK, width=1, fill="white")
        d.rectangle([mid - 8, a[1] + 1, b[0], a[1] + 5], outline=INK, width=1, fill="white")
        items.append({"label": label, "type": "window", "box_2d": norm(a[0], a[1] - 8, b[0], b[1] + 8)})

    # ドア
    for label, orient, c, s, e, side, kind, hinge_at in DOORS:
        mid = ((s + e) / 2, c + side * 0.1) if orient == "h" else (c + side * 0.1, (s + e) / 2)
        clear(orient, c, s, e, floor_at(*mid))
        L = (e - s) * PX
        if orient == "h":
            hinge = P(s if hinge_at == "s" else e, c)
            other = P(e if hinge_at == "s" else s, c)
        else:
            hinge = P(c, s if hinge_at == "s" else e)
            other = P(c, e if hinge_at == "s" else s)
        if kind == "swing":
            if orient == "h":
                leaf = (hinge[0], hinge[1] + side * L)
            else:
                leaf = (hinge[0] + side * L, hinge[1])
            d.line([hinge, leaf], fill=INK, width=3)
            # 円弧：吊り元を中心に、開いた戸の先から閉じた位置まで
            import math
            a1 = math.degrees(math.atan2(leaf[1] - hinge[1], leaf[0] - hinge[0]))
            a2 = math.degrees(math.atan2(other[1] - hinge[1], other[0] - hinge[0]))
            lo, hi = sorted((a1 % 360, a2 % 360))
            if hi - lo > 180:
                lo, hi = hi, lo + 360
            d.arc([hinge[0] - L, hinge[1] - L, hinge[0] + L, hinge[1] + L], lo, hi, fill=(90, 90, 90), width=1)
            xs, ys = [hinge[0], leaf[0], other[0]], [hinge[1], leaf[1], other[1]]
            box = (min(xs), min(ys), max(xs), max(ys))
        else:  # 折れ戸
            n = 2 if (e - s) < 0.9 else 4
            seg = L / n
            pts = []
            for k in range(n + 1):
                along = k * seg
                off = side * (seg * 0.55 if k % 2 else 0)
                pts.append((hinge[0] + along, hinge[1] + off) if orient == "h" else (hinge[0] + off, hinge[1] + along))
            d.line(pts, fill=INK, width=2)
            depth = seg * 0.6
            box = (hinge[0], min(hinge[1], hinge[1] + side * depth), other[0], max(hinge[1], hinge[1] + side * depth)) \
                if orient == "h" else (min(hinge[0], hinge[0] + side * depth), hinge[1], max(hinge[0], hinge[0] + side * depth), other[1])
        items.append({"label": label, "type": "door", "box_2d": norm(*box)})

    # 部屋名
    big, mid_f, sm = load_font(26), load_font(19), load_font(15)
    for label, text, r, kind in ROOMS:
        ax, ay, bx, by = box_m(r)
        cx, cy = (ax + bx) / 2, (ay + by) / 2
        if label == "玄関":
            cx = (P(DOMA[0], 0)[0] + P(DOMA[2], 0)[0]) / 2
            cy += 6
        if label == "K":
            cx += 20
            cy -= 20
        if label == "UB":
            cx = (ax + P(2.4, 0)[0]) / 2
        if label == "WC":
            cx = (ax + P(2.62, 0)[0]) / 2
        if label == "CL":
            cy -= 16
        if label == "共用廊下":
            cx, cy = P(2.45, 0)[0], cy + 4
        f = big if label.startswith("洋室") else sm if label in ("MB", "共用廊下", "バルコニー") else mid_f
        text_center(d, (cx, cy), text, f)

    # 表題（1K）と方位
    d.text((OX - 40, 18), "1K", fill=INK, font=load_font(34))
    d.text((OX + 20, 30), "洋室 6.2帖", fill=(70, 70, 70), font=load_font(17))
    nx, ny = W - 40, 44
    d.ellipse([nx - 20, ny - 20, nx + 20, ny + 20], outline=INK, width=2)
    d.polygon([(nx, ny - 18), (nx - 7, ny + 6), (nx, ny + 1), (nx + 7, ny + 6)], fill=INK)
    d.text((nx - 5, ny - 42), "N", fill=INK, font=load_font(14))
    return img, [it for it in items if it]


def main():
    img, items = draw()
    img.save(BASE / "sample_1k.png")
    (BASE / "sample_1k_rooms.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    conns = [{"from": a, "to": b, "via": v, "door_label": dl} for a, b, v, dl in CONNECTIONS]
    (BASE / "sample_1k_connections.json").write_text(json.dumps(conns, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"sample_1k.png  {W}×{H}  区画 {len(items)} 件  つながり {len(conns)} 件  "
          f"縮尺の基準 {SCALE['room']} {SCALE['area_m2']}m²（{PX} px/m）")


if __name__ == "__main__":
    main()
