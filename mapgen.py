"""
印刷用の防災マップ（A4 縦・階ごとに1ページ）を PDF で作る

冷蔵庫や玄関に貼り、停電でスマホが使えなくても家族が見て動けることが目的。
- 白黒印刷でも読めるよう、色ではなく線の種類（実線・破線）・記号（丸の中の漢字・✕・斜線）で区別する
- 文字は大きく（本文 12pt 以上相当）、BIZ UDゴシック（読みやすさに配慮した書体）を使う
- 判定結果（judge.py の図形）と、画面で集計した備蓄のまとめを受け取って描く
"""

import io
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

DPI = 300
PW, PH = 2480, 3508          # A4 縦（300dpi）
M = 120                      # 余白
INK = (0, 0, 0)
GRAY = (110, 110, 110)
LIGHT = (200, 200, 200)

# 日本語フォントは同梱しない（再配布できないため）。Windows 以外は環境変数 JP_FONT（太字は JP_FONT_BOLD）で指定するか、
# detect_rooms.FONT_CANDIDATES にある OS のフォントを使う
FONT_R = [r"C:\Windows\Fonts\BIZ-UDGothicR.ttc", r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\YuGothM.ttc"]
FONT_B = [p for p in [os.environ.get("JP_FONT_BOLD")] if p] + [
    r"C:\Windows\Fonts\BIZ-UDGothicB.ttc", r"C:\Windows\Fonts\meiryob.ttc", r"C:\Windows\Fonts\YuGothB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc"]
_fonts = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _fonts:
        from detect_rooms import FONT_CANDIDATES
        cands = (FONT_B if bold else []) + [p for p in [os.environ.get("JP_FONT")] if p] + FONT_R + FONT_CANDIDATES
        for p in cands:
            if Path(p).exists():
                _fonts[key] = ImageFont.truetype(p, size)
                break
        else:
            raise RuntimeError("日本語フォントが見つかりません。環境変数 JP_FONT にフォントファイルのパスを指定してください")
    return _fonts[key]


# 置き場所の記号（丸の中の漢字。白黒でも区別できる）
SUPPLY_MARK = {"water": "水", "food": "食", "light": "灯", "aid": "救", "bag": "袋"}
# 設備・防災用品の記号（四角の中の文字。丸の「備蓄」と形で区別する）
EQUIP_MARK = {"extinguisher": "消", "alarm": "報", "breaker": "電", "gas": "ガ", "valve": "水", "shoes": "靴"}
SUPPLY_NAME = {"water": "水", "food": "非常食", "light": "明かり", "aid": "救急用品"}


def text_center(d, xy, s, f, fill=INK, halo=0):
    tb = d.textbbox((0, 0), s, font=f)
    x, y = xy[0] - (tb[2] - tb[0]) / 2 - tb[0], xy[1] - (tb[3] - tb[1]) / 2 - tb[1]
    if halo:
        d.text((x, y), s, font=f, fill="white", stroke_width=halo, stroke_fill="white")
    d.text((x, y), s, font=f, fill=fill)


def wrap(d, s, f, width):
    """日本語を幅で折り返す"""
    lines, cur = [], ""
    for ch in s:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if d.textlength(cur + ch, font=f) > width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def draw_par(d, x, y, s, f, width, fill=INK, gap=1.45):
    for line in wrap(d, s, f, width):
        d.text((x, y), line, font=f, fill=fill)
        y += f.size * gap
    return y


def dashed(d, pts, width, dash=46, gap=26, fill=INK):
    """破線の折れ線"""
    on, left = True, dash
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        pos = 0.0
        while pos < seg:
            step = min(left, seg - pos)
            if on:
                a, b = pos / seg, (pos + step) / seg
                d.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)], fill=fill, width=width)
            pos += step
            left -= step
            if left <= 0:
                on = not on
                left = dash if on else gap


def arrows(d, pts, every=260, size=34, fill=INK):
    """経路の向きを示す矢じり（一定間隔）"""
    total, nxt = 0.0, every * 0.6
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        while seg and total + seg >= nxt:
            t = (nxt - total) / seg
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            ang = math.atan2(y1 - y0, x1 - x0)
            p1 = (x + size * math.cos(ang), y + size * math.sin(ang))
            p2 = (x + size * 0.8 * math.cos(ang + 2.5), y + size * 0.8 * math.sin(ang + 2.5))
            p3 = (x + size * 0.8 * math.cos(ang - 2.5), y + size * 0.8 * math.sin(ang - 2.5))
            d.polygon([p1, p2, p3], fill=fill, outline="white")
            nxt += every
        total += seg


def hatch(img, rect, spacing=26, width=5, fill=INK):
    """斜線の網かけ（倒れる範囲）"""
    x0, y0, x1, y1 = [int(v) for v in rect]
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    tile = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    td = ImageDraw.Draw(tile)
    for c in range(-(y1 - y0), x1 - x0, spacing):
        td.line([(c, 0), (c + (y1 - y0), y1 - y0)], fill=fill + (255,), width=width)
    img.paste(tile, (x0, y0), tile)


def xmark(d, x, y, r=34):
    d.ellipse([x - r * 1.5, y - r * 1.5, x + r * 1.5, y + r * 1.5], fill="white", outline=INK, width=6)
    d.line([x - r, y - r, x + r, y + r], fill=INK, width=14)
    d.line([x - r, y + r, x + r, y - r], fill=INK, width=14)


def supply_mark(d, x, y, key, r=46):
    d.ellipse([x - r, y - r, x + r, y + r], fill="white", outline=INK, width=7)
    text_center(d, (x, y), SUPPLY_MARK.get(key, "備"), font(int(r * 1.15), True))


def equip_mark(d, x, y, key, r=44):
    d.rounded_rectangle([x - r, y - r, x + r, y + r], radius=int(r * 0.25), fill="white", outline=INK, width=7)
    text_center(d, (x, y), EQUIP_MARK.get(key, "設"), font(int(r * 1.15), True))


def draw_legend(img, d, x, y, kind):
    sx, sy = x, y + 30
    if kind == "bed":
        d.rectangle([sx + 20, sy - 26, sx + 100, sy + 26], fill="white", outline=INK, width=6)
    elif kind == "solid":
        d.line([(sx, sy), (sx + 120, sy)], fill=INK, width=18)
    elif kind == "dash":
        dashed(d, [(sx, sy), (sx + 120, sy)], 16, 34, 18)
    elif kind == "hatch":
        hatch(img, (sx, sy - 26, sx + 120, sy + 26), 24, 6)
        d.rectangle([sx, sy - 26, sx + 120, sy + 26], outline=INK, width=7)
    elif kind == "hatch_light":
        hatch(img, (sx, sy - 26, sx + 120, sy + 26), 40, 3, GRAY)
        d.rectangle([sx, sy - 26, sx + 120, sy + 26], outline=GRAY, width=3)
    elif kind == "x":
        xmark(d, sx + 60, sy, 20)
    elif kind == "equip":
        equip_mark(d, sx + 60, sy, "extinguisher", 30)
    else:
        supply_mark(d, sx + 60, sy, "water", 32)


def floor_of(transforms, x):
    for t in transforms:
        if t["ox"] - 1 <= x <= t["ox"] + t["w"] * t["k"] + 1:
            return t["id"]
    return None


def split_by_floor(transforms, pts):
    """並べた平面の経路を、階ごとの区間に分ける（[(階, 点の列)]）"""
    out = []
    for p in pts:
        fid = floor_of(transforms, p[0])
        if out and out[-1][0] == fid and math.hypot(p[0] - out[-1][1][-1][0], p[1] - out[-1][1][-1][1]) < 40:
            out[-1][1].append(p)
        else:
            out.append((fid, [p]))
    return out


def render_floor_page(floor, t, geom, result, data, page_no, n_pages):
    """1階分のページを描く"""
    img = Image.new("RGB", (PW, PH), "white")
    d = ImageDraw.Draw(img)
    multi = n_pages > 1
    house = data.get("house_name") or "わが家"
    created = data.get("created") or ""

    # ---------- 見出し ----------
    d.rectangle([0, 0, PW, 300], fill=INK)
    d.text((M, 62), "わが家の防災マップ", font=font(118, True), fill="white")
    if multi:
        tb = d.textbbox((0, 0), floor["id"], font=font(150, True))
        d.rounded_rectangle([PW - M - (tb[2] - tb[0]) - 60, 50, PW - M, 250], radius=24, fill="white")
        d.text((PW - M - (tb[2] - tb[0]) - 30, 62), floor["id"], font=font(150, True), fill=INK)
    d.text((M, 214), f"{house}　｜　{created} 時点の家具と備蓄で作成", font=font(48), fill="white")

    # ---------- 間取りの範囲（部屋の枠の外接長方形） ----------
    rooms = [it for it in floor["items"] if it["type"] == "room"]
    W, H = t["w"], t["h"]
    bx = [(it["box_2d"][1] * W / 1000, it["box_2d"][0] * H / 1000, it["box_2d"][3] * W / 1000, it["box_2d"][2] * H / 1000) for it in rooms]
    cx0, cy0 = min(b[0] for b in bx) - 10, min(b[1] for b in bx) - 10
    cx1, cy1 = max(b[2] for b in bx) + 10, max(b[3] for b in bx) + 10
    tall = (cy1 - cy0) / (cx1 - cx0) > 1.25

    top = 360
    hz_line = data.get("hazard_line") or ""
    if hz_line:
        hf = font(38, True)
        lines = wrap(d, "この場所の想定　" + hz_line, hf, PW - 2 * M - 40)[:2]
        d.rectangle([M, 318, PW - M, 318 + 20 + len(lines) * 54], fill="white", outline=INK, width=4)
        for i, ln in enumerate(lines):
            d.text((M + 20, 328 + i * 54), ln, font=hf, fill=INK)
        top = 318 + 20 + len(lines) * 54 + 30
    legend_top = PH - 560 - 200   # 凡例の帯（この下に手書き欄とフッター）
    bottom = legend_top - 30
    if tall:   # 縦長の間取り：左に地図、右に文字
        area = (M, top, int(PW * 0.56), bottom)
        text_area = (int(PW * 0.56) + 70, top, PW - M, bottom)
    else:      # 横長・正方形：上に地図、下に文字
        area = (M, top, PW - M, int(PH * 0.45))
        text_area = (M, int(PH * 0.45) + 50, PW - M, bottom)
    aw, ah = area[2] - area[0], area[3] - area[1]
    s = min(aw / (cx1 - cx0), ah / (cy1 - cy0))
    ox = area[0] + (aw - (cx1 - cx0) * s) / 2
    oy = area[1] + (ah - (cy1 - cy0) * s) / 2

    def F(x, y):  # その階の画像の px → ページの px
        return ox + (x - cx0) * s, oy + (y - cy0) * s

    def C(x, y):  # 並べた平面の px → ページの px
        return F((x - t["ox"]) / t["k"], (y - t["oy"]) / t["k"])

    text_boxes = []  # 地図に書いた説明文の範囲（置き場所の名前を重ねないため）

    # 間取り図（薄いグレーにして、書き込みが目立つように）
    src = Image.open(floor["image"]).convert("L").crop((int(cx0), int(cy0), int(cx1), int(cy1)))
    src = src.resize((int((cx1 - cx0) * s), int((cy1 - cy0) * s)), Image.LANCZOS)
    src = ImageEnhance.Contrast(src).enhance(0.55)
    src = Image.eval(src, lambda v: int(120 + v * 135 / 255))
    img.paste(ImageOps.grayscale(src).convert("RGB"), (int(ox), int(oy)))
    d.rectangle([ox - 4, oy - 4, ox + (cx1 - cx0) * s + 4, oy + (cy1 - cy0) * s + 4], outline=LIGHT, width=3)

    fid = floor["id"]
    on_floor = lambda x: floor_of(geom["transforms"], x) == fid  # noqa: E731

    # ---------- 倒れる危険のある家具 ----------
    for f in geom["furniture"]:
        if not on_floor(f["rect"][0]):
            continue
        r = [*C(f["rect"][0], f["rect"][1]), *C(f["rect"][2], f["rect"][3])]
        level = f.get("measure", "none")
        if f.get("fall") and level != "strong":
            fr = [*C(f["fall"][0], f["fall"][1]), *C(f["fall"][2], f["fall"][3])]
            if level == "none":   # 対策なし：太線＋濃い斜線（目立つ）
                hatch(img, fr, spacing=24, width=6)
                d.rectangle(fr, outline=INK, width=9)
            else:                 # 一部対策済み：細い破線＋薄い斜線
                hatch(img, fr, spacing=40, width=3, fill=GRAY)
                dashed(d, [(fr[0], fr[1]), (fr[2], fr[1]), (fr[2], fr[3]), (fr[0], fr[3]), (fr[0], fr[1])], 4, 18, 14, fill=GRAY)
        d.rectangle(r, fill=(70, 70, 70) if level == "none" else (170, 170, 170), outline=INK, width=4)
        name = f["name"] + ("（固定済）" if level == "strong" else "（一部対策）" if level == "weak" else "")
        lf = font(46, level == "none")
        tw = d.textlength(name, font=lf)
        lx = min(max(r[0], ox), ox + (cx1 - cx0) * s - tw)
        ly = r[1] - 60 if r[1] - 60 > oy else r[3] + 8
        d.text((lx, ly), name, font=lf, fill=INK, stroke_width=6, stroke_fill="white")

    # 寝る位置（家族の人数分）
    persons = data.get("persons") or [{"who_ja": "", "geometry": geom}]
    beds = data.get("beds") or [{"who_ja": "", "bed": geom.get("bed")}]
    for bd in beds:
        bed = bd.get("bed")
        if not bed or not on_floor(bed[0]):
            continue
        b = [*C(bed[0], bed[1]), *C(bed[2], bed[3])]
        d.rectangle(b, fill="white", outline=INK, width=8)
        who = bd.get("who_ja") or ""
        if who:  # 家族が複数：箱の中は「誰の」だけ（「寝る位置」は凡例で）
            bw, bh = b[2] - b[0], b[3] - b[1]
            vertical = bh > bw * 1.6 and bw < 60 * len(who)
            text = "\n".join(who) if vertical else who
            size = int(max(30, min(56, (bh / max(1, len(who)) * 0.8) if vertical else bw / max(1, len(who)) * 0.85)))
            text_center(d, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), text, font(size, True))
        else:
            narrow = b[2] - b[0] < 200
            text_center(d, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), "寝る\n位置" if narrow else "寝る位置", font(54, True))

    # 部屋の名前（大きく）。元の図面の文字や線と重ならないよう、部屋の中で暗い画素が少ない位置を選ぶ
    for it, (x0, y0, x1, y1) in zip(rooms, bx):
        (px0, py0), (px1, py1) = F(x0, y0), F(x1, y1)
        size = int(max(34, min(78, (px1 - px0) / max(2, len(it["label"])) * 0.95, (py1 - py0) * 0.42)))
        f_ = font(size, True)
        tb = d.textbbox((0, 0), it["label"], font=f_)
        lw, lh = tb[2] - tb[0], tb[3] - tb[1]
        best = None
        for fy in (0.5, 0.72, 0.28, 0.85, 0.15):
            cx_, cy_ = (px0 + px1) / 2, py0 + (py1 - py0) * fy
            box = (int(cx_ - lw / 2 - ox), int(cy_ - lh / 2 - oy), int(cx_ + lw / 2 - ox), int(cy_ + lh / 2 - oy))
            box = (max(0, box[0]), max(0, box[1]), min(src.width, box[2]), min(src.height, box[3]))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            dark = sum(1 for v in src.crop(box).getdata() if v < 205) / ((box[2] - box[0]) * (box[3] - box[1]))
            if best is None or dark < best[0] - 0.01:
                best = (dark, cx_, cy_)
        if best:
            text_center(d, (best[1], best[2]), it["label"], f_, fill=(60, 60, 60), halo=8)

    # ---------- 避難経路（家族の人数分。重なる所は1本に見える） ----------
    hits = []
    for pr in persons:
        hp = (pr["geometry"].get("blocked", {}).get("玄関") or {}).get("hit")
        if hp and not any(math.hypot(hp[0] - q[0], hp[1] - q[1]) < 20 for q in hits):
            hits.append(hp)
    route_jobs = []
    for pr in persons:
        g_ = pr["geometry"]
        rt, bl = g_.get("routes", {}), g_.get("blocked", {})
        exit_pts = rt.get("玄関") or (bl.get("玄関") or {}).get("path")
        who = f"（{pr['who_ja']}）" if pr.get("who_ja") and len(persons) > 1 else ""
        route_jobs += [("バルコニー", rt.get("バルコニー"), "dash", who), ("玄関", exit_pts, "solid", who)]
    hit_pt = hits[0] if hits else None
    for name, pts, style, who in route_jobs:
        if not pts:
            continue
        segs = split_by_floor(geom["transforms"], pts)
        mine = [sg for f_, sg in segs if f_ == fid and len(sg) >= 2]
        for seg_floor, seg in segs:
            if seg_floor != fid or len(seg) < 2:
                continue
            P = [C(*p) for p in seg]
            if style == "solid":
                d.line(P, fill="white", width=34, joint="curve")
                d.line(P, fill=INK, width=18, joint="curve")
            else:
                d.line(P, fill="white", width=30, joint="curve")
                dashed(d, P, 16)
            arrows(d, P)
            # 道の名前は出発点の横に（目的地には置き場所の記号が重なりやすいため）。階をまたぐときは終わりに「階段へ」
            first_floor, last_floor = segs[0][0], segs[-1][0]
            lab = ("① 玄関へ" if name == "玄関" else "② バルコニーへ") + who
            if seg is mine[0]:
                text = lab if first_floor == fid else f"{lab}（続き）"
                # 候補の位置から、✕・置き場所の記号から最も離れた所に置く
                busy = [C(*hit_pt)] if hit_pt and on_floor(hit_pt[0]) else []
                busy += [C(g["x"], g["y"]) for g in geom.get("supplies", []) + geom.get("equipment", []) if on_floor(g["x"])]
                busy += [C((f_["rect"][0] + f_["rect"][2]) / 2, (f_["rect"][1] + f_["rect"][3]) / 2)
                         for f_ in geom["furniture"] if on_floor(f_["rect"][0])]
                # 家具の名前と「ふさがる」の説明文の位置も避ける
                busy += [C(f_["rect"][0], f_["rect"][1] - 10) for f_ in geom["furniture"] if on_floor(f_["rect"][0])]
                if hit_pt and on_floor(hit_pt[0]):
                    hx_, hy_ = C(*hit_pt)
                    busy += [(hx_ + 160, hy_), (hx_ + 260, hy_ + 30)]
                # 置き場所の記号（丸・四角）の範囲。道の名前はここに重ねない（記号は動かさない）
                mark_boxes = [(mx - 52, my - 52, mx + 52, my + 52)
                              for mx, my in (C(g["x"], g["y"]) for g in geom.get("supplies", []) + geom.get("equipment", [])
                                             if on_floor(g["x"]))]

                def hit_any(b, boxes):
                    return any(b[0] < m[2] and m[0] < b[2] and b[1] < m[3] and m[1] < b[3] for m in boxes)

                # 候補：出発点の近く（これまでどおり）＋道の全体に沿った位置 × 文字の大きさ（54 → 46 → 40）
                cands = []  # (x, y, 文字の大きさ, 幅, 出発点の近くか)
                ks = sorted(set(range(0, min(len(P), 30), 3)) | set(range(0, len(P), max(1, len(P) // 12))))
                for size in (54, 46, 40):
                    tw = d.textlength(text, font=font(size, True))
                    for k in ks:
                        px_, py_ = P[k]
                        for c in ((px_ + 36, py_ - 30), (px_ - tw - 36, py_ - 30), (px_ + 36, py_ + 30),
                                  (px_ - tw / 2, py_ - 100), (px_ - tw / 2, py_ + 50)):
                            cands.append((c[0], c[1], size, tw, k < 30))

                def rank(c):
                    x_, y_, size, tw, near_start = c
                    b = (x_ - 8, y_ - 4, x_ + tw + 8, y_ + size * 1.22)
                    inside = (ox <= x_ and x_ + tw <= ox + (cx1 - cx0) * s
                              and oy <= y_ and y_ + size * 1.22 <= oy + (cy1 - cy0) * s)
                    cx_, cy_ = x_ + tw / 2, y_ + size / 2
                    far = min([math.hypot(cx_ - bx_, cy_ - by_) for bx_, by_ in busy] or [9999])
                    # 優先順：地図の中に収まる → 記号と重ならない → ほかの道の名前と重ならない
                    #         → 出発点の近く → 大きい文字 → ✕・記号から遠い
                    return (inside, not hit_any(b, mark_boxes), not hit_any(b, text_boxes), near_start, size, far)
                lx_, ly_, size, tw, _ = max(cands, key=rank)
                d.text((lx_, ly_), text, font=font(size, True), fill=INK, stroke_width=9, stroke_fill="white")
                text_boxes.append((lx_ - 8, ly_ - 4, lx_ + tw + 8, ly_ + size * 1.22))
            if last_floor != fid and seg is mine[-1]:
                ex, ey = P[-1]
                d.text((ex + 30, ey + 10), "階段へ", font=font(50, True), fill=INK, stroke_width=8, stroke_fill="white")
                text_boxes.append((ex + 22, ey + 6, ex + 200, ey + 70))
    for hit in hits:
        if not on_floor(hit[0]):
            continue
        hx, hy = C(*hit)
        xmark(d, hx, hy)
        d.text((hx + 70, hy - 28), "倒れた家具で\nふさがる", font=font(44, True), fill=INK, stroke_width=7, stroke_fill="white")
        text_boxes.append((hx - 40, hy - 40, hx + 360, hy + 90))

    # 置き場所（丸）と設備・防災用品（四角）：先に記号を描き、名前は重ならない位置に置く
    marks = []   # (x, y, ラベル, 文字の大きさ)
    for sp in data.get("supplies", []):
        g = next((g for g in geom.get("supplies", []) if g["name"] == sp["name"]), None)
        if not g or not on_floor(g["x"]):
            continue
        x, y = C(g["x"], g["y"])
        supply_mark(d, x, y, sp.get("key"))
        marks.append((x, y, (sp.get("label") or sp["name"]) + ("（取りに行けない）" if sp.get("unusable") else ""), 44))
    for eq in data.get("equipment", []):
        g = next((g for g in geom.get("equipment", []) if g["name"] == eq["name"]), None)
        if not g or not on_floor(g["x"]):
            continue
        x, y = C(g["x"], g["y"])
        equip_mark(d, x, y, eq.get("key"))
        marks.append((x, y, (eq.get("label") or eq["name"]) + ("（地震後は届かない）" if eq.get("unusable") else ""), 40))
    # 名前を置いてよい範囲：縦長は地図の列（右の文字の欄に出さない）、横長は地図の帯
    lim = (M, area[1] - 20, area[2] + 30, area[3] + 20)
    taken = [((x - 50, y - 50, x + 50, y + 50), 3) for x, y, _, _ in marks] + [(b, 2) for b in text_boxes]  # (範囲, 重み)

    def over(a, b):
        w_, h_ = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
        return w_ * h_ if w_ > 0 and h_ > 0 else 0

    for x, y, label, fs in marks:
        best = None
        for size in (fs, fs - 6):
            lf_ = font(size, True)
            tw, th = d.textlength(label, font=lf_), size * 1.15
            cands = [(x + 58, y - th / 2), (x - 58 - tw, y - th / 2), (x - tw / 2, y + 56), (x - tw / 2, y - 56 - th),
                     (x + 40, y + 50), (x - 40 - tw, y + 50), (x + 40, y - 50 - th), (x - 40 - tw, y - 50 - th)]
            for i, (lx, ly) in enumerate(cands):
                box = (lx - 6, ly - 4, lx + tw + 6, ly + th + 4)
                out_ = max(0, lim[0] - box[0]) + max(0, box[2] - lim[2]) + max(0, lim[1] - box[1]) + max(0, box[3] - lim[3])
                score = sum(over(box, t_) * w_ for t_, w_ in taken) + out_ * 400 + i * 30 + (fs - size) * 200
                if best is None or score < best[0]:
                    best = (score, lx, ly, lf_, box)
        _, lx, ly, lf_, box = best
        taken.append((box, 1))
        d.text((lx, ly), label, font=lf_, fill=INK, stroke_width=7, stroke_fill="white")

    # ---------- 文字の欄 ----------
    # 横長の間取り：左の列に「地震が起きたら」、右の列に「逃げ道」と「備蓄のまとめ」
    # 縦長の間取り：右の1列に順に並べる。凡例は手書き欄の上に、横いっぱいの帯で
    tx0, ty, tx1, ty1 = text_area
    tw = tx1 - tx0
    twocol = not tall
    colw = (tw - 70) / 2 if twocol else tw
    col2x = tx0 + colw + 70
    many = len(data.get("persons") or []) > 1

    def head(x, y, s_):
        d.rectangle([x, y + 8, x + 16, y + 62], fill=INK)
        d.text((x + 34, y), s_, font=font(58, True), fill=INK)
        return y + 84

    # 地震が起きたら
    y = head(tx0, ty, "地震が起きたら")
    sf = font(46 if twocol else 44)
    for i, step in enumerate(data.get("steps") or [], 1):
        d.ellipse([tx0, y + 2, tx0 + 60, y + 62], fill=INK)
        text_center(d, (tx0 + 30, y + 32), str(i), font(42, True), fill="white")
        y = draw_par(d, tx0 + 82, y, step, sf, colw - 82, gap=1.38) + 14

    # 逃げ道（横長は右の列の上）
    ex, ey = (col2x, ty) if twocol else (tx0, y + 16)
    ey = head(ex, ey, "逃げ道")
    ef = font(40 if many else 44)
    for line in data.get("escape", {}).get(fid, []):
        if ey > bottom - 2 * ef.size * 1.4:  # 入りきらないときは省く（凡例・手書き欄に重ねない）
            d.text((ex, ey), "…（ほかは画面で確認）", font=font(38), fill=GRAY)
            ey += 56
            break
        ey = draw_par(d, ex, ey, line, ef, colw, gap=1.38) + 8

    # 備蓄のまとめ
    x2, y2 = ex, ey + 24
    y2 = head(x2, y2, "備蓄のまとめ")
    st = data.get("stock") or {}
    if st.get("people"):
        for label, all_, use in (("水", st.get("water_days"), st.get("water_usable")), ("食料（主食）", st.get("food_days"), st.get("food_usable"))):
            d.text((x2, y2), label, font=font(46, True), fill=INK)
            d.text((x2 + 330, y2 - 4), f"{all_} 日分", font=font(54, True), fill=INK)
            y2 += 68
            if use is not None and use != all_:
                d.text((x2 + 30, y2 - 6), f"地震後に取りに行ける分は {use} 日分", font=font(38), fill=(60, 60, 60))
                y2 += 54
        y2 = draw_par(d, x2, y2 + 2, f"{st['people']}人分。目安：水1人1日3L・主食1人1日3食、最低3日・推奨7日。", font(34), colw, fill=GRAY) + 10
        if st.get("target_days"):
            y2 = draw_par(d, x2, y2, f"この場所では浸水が「{st['target_class']}」続く想定のため、{st['target_days']}日分が目安"
                          "（浸水継続時間の想定）。", font(38, True), colw) + 10
    else:
        y2 = draw_par(d, x2, y2, "備蓄の中身が未登録です。", font(44), colw) + 10
    if st.get("expiring"):
        d.text((x2, y2), "期限が近いもの・切れたもの", font=font(42, True), fill=INK)
        y2 += 58
        for e in st["expiring"][:3]:
            if y2 > bottom - 50:
                break
            y2 = draw_par(d, x2 + 20, y2, f"・{e}", font(38), colw - 20) + 2

    # 凡例（手書き欄の上に、横いっぱいの帯で）
    ly = legend_top
    d.text((M, ly), "凡例", font=font(44, True), fill=INK)
    has_eq = bool(data.get("equipment"))
    has_bag = any(sp.get("key") == "bag" for sp in data.get("supplies", []))
    items = [("bed", "寝る位置"), ("solid", "① 玄関への道"), ("dash", "② 別の逃げ道"), ("x", "家具でふさがる所"),
             ("hatch", "倒れる範囲（対策なし）"), ("hatch_light", "倒れる範囲（一部対策）"),
             ("mark", "置き場所 水・食・灯・救" + ("・袋" if has_bag else "")),
             ("equip", "設備（四角）消・報・電・ガ・水・靴") if has_eq else ("none", "")]
    cols, cw = 4, (PW - 2 * M) / 4
    lf = font(34)
    for i, (kind, label) in enumerate(items):
        if kind == "none":
            continue
        x = M + (i % cols) * cw
        yy = ly + 64 + (i // cols) * 74
        draw_legend(img, d, x, yy, kind)
        draw_par(d, x + 140, yy + 8, label, lf, cw - 150)

    # ---------- 手書き欄 ----------
    by = PH - 520
    d.text((M, by), "書き込み欄", font=font(46, True), fill=INK)
    fields = ["わが家の集合場所", "近くの避難場所", "連絡先"]
    fw = (PW - 2 * M - 2 * 60) / 3
    for i, lab in enumerate(fields):
        fx = M + i * (fw + 60)
        d.text((fx, by + 80), f"{lab}：", font=font(42, True), fill=INK)
        d.line([(fx, by + 230), (fx + fw, by + 230)], fill=INK, width=4)
        d.line([(fx, by + 160), (fx + fw, by + 160)], fill=LIGHT, width=2)

    # ---------- フッター ----------
    d.line([(M, PH - 250), (PW - M, PH - 250)], fill=LIGHT, width=3)
    notes = ["判定は簡易的な想定です。対策をしても、揺れの大きさや取り付けの状態によっては家具が倒れることがあります。"
             "家具や備蓄を変えたら、作り直して貼り替えてください。", *(data.get("hazard_notes") or [])]
    ff = font(31 if data.get("hazard_notes") else 38)
    fy = PH - 232
    for n_ in notes:
        fy = draw_par(d, M, fy, n_, ff, PW - 2 * M - 300, fill=GRAY, gap=1.32) + 4
    d.text((PW - M - 260, PH - 105), f"{page_no} / {n_pages} ページ", font=font(36), fill=GRAY)
    return img


def build_pdf(data: dict, floors: list[dict]) -> tuple[bytes, list[Image.Image]]:
    """data: 画面から送られた内容、floors: [{"id", "image": Path, "items"}]。(PDF のバイト列, ページ画像) を返す"""
    geom = {**data["geometry"], "transforms": data["transforms"]}
    T = {t["id"]: t for t in data["transforms"]}
    pages = [render_floor_page(f, T[f["id"]], geom, data["result"], data, i + 1, len(floors))
             for i, f in enumerate(floors) if f["id"] in T]
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=DPI)
    return buf.getvalue(), pages
