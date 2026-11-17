"""
間取りの区画 JSON と家具配置から、地震時の転倒リスクと避難経路を幾何計算で判定する（AI は使わない）

使い方:
  python judge.py                       # layout_test.json を読み、judge_result.json / judge_result.png を出力
  python judge.py my_layout.json

判定の考え方:
- 縮尺: 基準の部屋（洋室）の面積 m² と、その枠のピクセル面積から 1m あたりのピクセル数を求める
- 倒れる範囲: 家具の正面方向に「高さ」分だけ伸ばした長方形（家具がある部屋の枠で切る）
- 経路: 10cm グリッドで、部屋の枠内を歩ける床とする。違う部屋へは connections（部屋のつながり）に
  書かれた所だけ移れる。via=door/window はそのドア・窓の枠の中、via=opening（壁のないひと続きの境界）は
  2つの部屋の枠が接する所。connections がない場合は、どのドア・窓の枠でも部屋を移れるものとし、
  open_connections に書いた組み合わせをひと続きの境界として扱う（従来の動作）。
  設備・家具・倒れた家具は障害物で、人が通れる幅を見込んで障害物から 20cm 以内は通れないものとする
"""

import argparse
import heapq
import json
import math
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from detect_rooms import load_font

CELL = 0.1        # グリッドの1マス (m)
CLEARANCE = 0.2   # 障害物から離れる距離 (m)。通れる幅はおよそ 2倍 + 1マス
REACH = 0.6       # 備蓄品に「手が届く」とみなす距離 (m)
HEAD_LEN = 0.6    # ベッドの頭側とみなす長さ (m)
BAG_NEAR = 3.0    # 非常持ち出し袋が「玄関の近く」とみなす、玄関からの歩く距離 (m)（目安）
# 消火器と火元の距離の区切り (m)。出典のある基準ではなく、このアプリの目安（画面・助言・地図で断定しない）
EXT_CLOSE = 1.0   # これより近いと、火が出たときに取りにくいことがある
EXT_FAR = 7.0     # これより遠いと、すぐ取りに行けないことがある
WEAK_FACTOR = 0.5 # 「倒れにくい」対策のとき、倒れる範囲を高さの何割にするか
DRAW_SCALE = 2    # 出力画像の拡大率

OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}
DIR_JA = {"north": "北", "south": "南", "east": "東", "west": "西"}


# ---------- 幾何の基本 ----------

def rect_overlap(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None


def rect_area(r):
    return (r[2] - r[0]) * (r[3] - r[1]) if r else 0.0


def r2(r):
    return [round(v, 2) for v in r]


class Plan:
    """区画 JSON（0〜1000 正規化）を実寸 (m) で扱う"""

    def __init__(self, image_path: Path, items: list[dict], scale_ref: dict):
        self.image = Image.open(image_path).convert("RGB")
        self.W, self.H = self.image.size
        self.items = items
        ref = self.find(scale_ref["room"], "room")
        ymin, xmin, ymax, xmax = ref["box_2d"]
        w_px = (xmax - xmin) / 1000 * self.W
        h_px = (ymax - ymin) / 1000 * self.H
        self.ppm = math.sqrt(w_px * h_px / scale_ref["area_m2"])  # 1m あたりのピクセル数
        self.scale_info = {
            "基準の部屋": ref["label"],
            "基準の面積_m2": scale_ref["area_m2"],
            "枠のピクセル寸法": [round(w_px, 1), round(h_px, 1)],
            "px_per_m": round(self.ppm, 2),
            "基準の部屋の寸法_m": [round(w_px / self.ppm, 2), round(h_px / self.ppm, 2)],
        }

    def find(self, name, type_=None):
        cands = [it for it in self.items if name in it["label"] and (type_ is None or it["type"] == type_)]
        if not cands:
            raise SystemExit(f"検出結果に「{name}」（type={type_}）が見つかりません")
        exact = [c for c in cands if c["label"] == name]
        return (exact or cands)[0]

    def box_m(self, item):
        ymin, xmin, ymax, xmax = item["box_2d"]
        return (xmin / 1000 * self.W / self.ppm, ymin / 1000 * self.H / self.ppm,
                xmax / 1000 * self.W / self.ppm, ymax / 1000 * self.H / self.ppm)

    def rooms(self):
        return [it for it in self.items if it["type"] == "room"]

    def room_at(self, x, y):
        hits = [r for r in self.rooms() if (b := self.box_m(r))[0] <= x <= b[2] and b[1] <= y <= b[3]]
        return min(hits, key=lambda r: rect_area(self.box_m(r))) if hits else None

    def room_indices(self, name):
        """名前に合う部屋の index（rooms() の並び）。完全一致を優先"""
        rooms = self.rooms()
        exact = [i for i, r in enumerate(rooms) if r["label"] == name]
        return exact or [i for i, r in enumerate(rooms) if name and name in r["label"]]

    @property
    def size_m(self):
        return self.W / self.ppm, self.H / self.ppm


# ---------- 家具の配置 ----------

def place(spec, plan: Plan):
    """家具の設置位置（足元の長方形）と向きを求める"""
    if "fixture" in spec:
        fx = plan.find(spec["fixture"], "fixture")
        rect = plan.box_m(fx)
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        room = plan.room_at(cx, cy)
        facing = spec["facing"]
        where = f"{fx['label']}（{room['label'] if room else '?'}）"
    elif "wall" in spec:
        room = plan.find(spec["room"], "room")
        R = plan.box_m(room)
        wall, f, w, d = spec["wall"], spec.get("from_m", 0.0), spec["width"], spec["depth"]
        if wall == "north":
            rect = (R[0] + f, R[1], R[0] + f + w, R[1] + d)
        elif wall == "south":
            rect = (R[0] + f, R[3] - d, R[0] + f + w, R[3])
        elif wall == "west":
            rect = (R[0], R[1] + f, R[0] + d, R[1] + f + w)
        else:  # east
            rect = (R[2] - d, R[1] + f, R[2], R[1] + f + w)
        facing = OPPOSITE[wall]
        where = f"{room['label']}の{DIR_JA[wall]}の壁沿い"
    else:  # center 指定
        cx, cy = spec["center"]
        facing = spec["facing"]
        w, d = spec["width"], spec["depth"]
        hw, hd = (w / 2, d / 2) if facing in ("north", "south") else (d / 2, w / 2)
        rect = (cx - hw, cy - hd, cx + hw, cy + hd)
        room = plan.room_at(cx, cy)
        where = f"{room['label'] if room else '?'}（中心指定）"
    return rect, facing, room, where


def fall_rect(rect, facing, height, room_rect):
    x0, y0, x1, y1 = rect
    fr = {
        "south": (x0, y1, x1, y1 + height),
        "north": (x0, y0 - height, x1, y0),
        "east": (x1, y0, x1 + height, y1),
        "west": (x0 - height, y0, x0, y1),
    }[facing]
    # 壁を突き抜けては倒れないので、家具がある部屋の枠で切る
    return rect_overlap(fr, room_rect) if room_rect else fr


# ---------- グリッドと経路探索 ----------

class Grid:
    def __init__(self, plan: Plan, connections=None, open_pairs=()):
        self.plan = plan
        wm, hm = plan.size_m
        self.nx, self.ny = math.ceil(wm / CELL), math.ceil(hm / CELL)
        xs = (np.arange(self.nx) + 0.5) * CELL
        ys = (np.arange(self.ny) + 0.5) * CELL
        self.X, self.Y = np.meshgrid(xs, ys)

        # 各マスがどの部屋か（重なったら小さい部屋を優先）
        self.room_id = np.full((self.ny, self.nx), -1)
        rooms = plan.rooms()
        self.room_labels = [r["label"] for r in rooms]
        self.room_masks = [self.mask(plan.box_m(r)) for r in rooms]
        for idx in sorted(range(len(rooms)), key=lambda i: -rect_area(plan.box_m(rooms[i]))):
            self.room_id[self.room_masks[idx]] = idx

        # 部屋の境界を越えられる場所（link）: (マスク, 行き来できる部屋 index の集合)
        self.links = []
        self.portals = {}      # 階段：マス → 別の階の同じ位置のマス（階をまたぐ移動）
        self.link_notes = []   # 判定に使ったつながり（結果に書き出す）
        self.link_warnings = []
        all_ids = set(range(len(rooms)))
        if connections:
            for c in connections:
                self.add_connection(c)
        else:
            # 従来の動作: どのドア・窓でも部屋を移れる + open_connections はひと続き
            for it in plan.items:
                if it["type"] in ("door", "window"):
                    self.links.append((self.dilate(self.mask(plan.box_m(it)), 1), all_ids))
            for a, b in open_pairs:
                self.add_connection({"from": a, "to": b, "via": "opening"})
            self.link_notes.insert(0, "connections がないため、すべてのドア・窓の枠で部屋を移れるものとした")

        # ドア・窓は壁の厚みをまたぐので、その範囲の「部屋の外」（壁の厚み）も通れるようにする
        self.connector = np.zeros((self.ny, self.nx), dtype=bool)
        self.link_bits = np.zeros((self.ny, self.nx), dtype=np.int64)
        for k, (m, _) in enumerate(self.links):
            self.connector |= m
            self.link_bits[m] |= 1 << k
        self.room_id[(self.room_id < 0) & self.connector] = -2  # -2 = 部屋に属さない出入口
        self.in_room = self.room_id != -1

    def add_connection(self, c):
        plan = self.plan
        ia, ib = plan.room_indices(c.get("from")), plan.room_indices(c.get("to"))
        desc = f"{c.get('from')}⇄{c.get('to')}"
        if not ia or not ib:
            self.link_warnings.append(f"{desc}: 部屋が見つからないため無視")
            return
        ma = np.any([self.room_masks[i] for i in ia], axis=0)
        mb = np.any([self.room_masks[i] for i in ib], axis=0)
        via = c.get("via", "door")
        if via == "stairs":
            # 階段：2つの階の階段の枠を、枠の中の相対位置で対応させてつなぐ（上り下りも歩いた距離で数える）
            ra, rb = plan.box_m(plan.rooms()[ia[0]]), plan.box_m(plan.rooms()[ib[0]])
            for src, dst, msk in ((ra, rb, self.room_masks[ia[0]]), (rb, ra, self.room_masks[ib[0]])):
                for y, x in zip(*np.nonzero(msk)):
                    u = (self.X[y, x] - src[0]) / max(src[2] - src[0], 1e-6)
                    v = (self.Y[y, x] - src[1]) / max(src[3] - src[1], 1e-6)
                    tx = min(self.nx - 1, max(0, int((dst[0] + u * (dst[2] - dst[0])) / CELL)))
                    ty = min(self.ny - 1, max(0, int((dst[1] + v * (dst[3] - dst[1])) / CELL)))
                    self.portals[(int(y), int(x))] = (ty, tx)
            self.link_notes.append(f"{desc}（階段）")
            return
        if via == "opening":
            # 壁のないひと続きの境界: 2つの部屋の枠が接する（または壁の厚みほど離れている）所
            m = self.dilate(ma, 2) & self.dilate(mb, 2)
            note = f"{desc}（ひと続き）"
        else:
            types_ = ("door", "window")
            cands = [it for it in plan.items if it["type"] in types_]
            label = c.get("door_label")
            named = [it for it in cands if label and it["label"] == label] or                     [it for it in cands if label and label in it["label"]]
            if not named:
                # ドア名がない・見つからない: 両方の部屋に接するドア・窓を使う
                named = [it for it in cands if (it["type"] == via or via not in types_)
                         and (self.dilate(self.mask(plan.box_m(it)), 2) & ma).any()
                         and (self.dilate(self.mask(plan.box_m(it)), 2) & mb).any()]
            m = np.zeros((self.ny, self.nx), dtype=bool)
            for it in named:
                m |= self.dilate(self.mask(plan.box_m(it)), 1)
            note = f"{desc}（{'・'.join(it['label'] for it in named) or via}）"
        if not m.any():
            self.link_warnings.append(f"{desc}: 境界が見つからないため無視")
            return
        self.links.append((m, set(ia) | set(ib)))
        self.link_notes.append(note)

    def mask(self, rect):
        if not rect:
            return np.zeros((self.ny, self.nx), dtype=bool)
        x0, y0, x1, y1 = rect
        return (self.X >= x0) & (self.X <= x1) & (self.Y >= y0) & (self.Y <= y1)

    def near(self, x, y, r):
        return (self.X - x) ** 2 + (self.Y - y) ** 2 <= r * r

    @staticmethod
    def dilate(m, cells):
        out = m.copy()
        ny, nx = m.shape
        for dy in range(-cells, cells + 1):
            for dx in range(-cells, cells + 1):
                if dx * dx + dy * dy > cells * cells:
                    continue
                src = m[max(0, -dy):ny - max(0, dy), max(0, -dx):nx - max(0, dx)]
                out[max(0, dy):ny - max(0, -dy), max(0, dx):nx - max(0, -dx)] |= src
        return out

    def can_step(self, a, b):
        ra, rb = self.room_id[a], self.room_id[b]
        if ra == -1 or rb == -1:
            return False
        if ra == rb >= 0:
            return True
        common = int(self.link_bits[a] & self.link_bits[b])
        k = 0
        while common:
            if common & 1:
                ids = self.links[k][1]
                if (ra < 0 or ra in ids) and (rb < 0 or rb in ids):
                    return True
            common >>= 1
            k += 1
        return False

    def route(self, obstacles, sources, goals, use_portals=True):
        """sources から goals への最短経路 (Dijkstra, 8方向 + 階段)。(距離 m, 経路のマス列) か (None, [])"""
        sources = sources & self.in_room & ~obstacles
        goals = goals & self.in_room & ~obstacles
        passable = (self.in_room & ~self.dilate(obstacles, round(CLEARANCE / CELL))) | sources | goals

        dist = np.full(passable.shape, np.inf)
        prev = {}
        heap = []
        for y, x in zip(*np.nonzero(sources)):
            dist[y, x] = 0.0
            heap.append((0.0, int(y), int(x)))
        heapq.heapify(heap)
        while heap:
            d, y, x = heapq.heappop(heap)
            if d > dist[y, x]:
                continue
            if goals[y, x]:
                path = [(y, x)]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                return round(d, 1), path[::-1]
            if use_portals and (y, x) in self.portals:
                ty, tx = self.portals[(y, x)]
                if passable[ty, tx]:
                    nd = d + CELL
                    if nd < dist[ty, tx]:
                        dist[ty, tx] = nd
                        prev[(ty, tx)] = (y, x)
                        heapq.heappush(heap, (nd, ty, tx))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == dx == 0:
                        continue
                    ny_, nx_ = y + dy, x + dx
                    if not (0 <= ny_ < self.ny and 0 <= nx_ < self.nx) or not passable[ny_, nx_]:
                        continue
                    if not self.can_step((y, x), (ny_, nx_)):
                        continue
                    if dy and dx:  # 角をすり抜けない
                        if not (passable[y, nx_] and passable[ny_, x]):
                            continue
                        if not (self.can_step((y, x), (y, nx_)) and self.can_step((y, x), (ny_, x))):
                            continue
                    nd = d + CELL * (math.sqrt(2) if dy and dx else 1.0)
                    if nd < dist[ny_, nx_]:
                        dist[ny_, nx_] = nd
                        prev[(ny_, nx_)] = (y, x)
                        heapq.heappush(heap, (nd, ny_, nx_))
        return None, []


# ---------- 判定 ----------

def load_plan_json(path: Path):
    """区画 JSON を読む。配列（区画だけ）でも {"items": [...], "connections": [...]} でもよい"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data, None
    return data.get("items", []), data.get("connections")


def judge_core(layout: dict, base: Path):
    """判定する。(結果 JSON, 描画用の中間データ) を返す。

    layout には rooms_json（ファイル）の代わりに plan_items / connections を直接入れてもよい（Web 用）。
    家具は fixture / wall+from_m / center、備蓄品は room+at（部屋内の相対位置）か at_m（絶対位置 m）。
    """
    if "plan_items" in layout:
        items, connections = layout["plan_items"], layout.get("connections")
    else:
        items, connections = load_plan_json(base / layout["rooms_json"])
        if connections is None and layout.get("connections_json"):
            connections = json.loads((base / layout["connections_json"]).read_text(encoding="utf-8"))
    plan = Plan(base / layout["image"], items, layout["scale_ref"])
    grid = Grid(plan, connections, layout.get("open_connections", []))

    # ベッド
    bspec = layout["bed"]
    bed_rect, bed_facing, _, bed_where = place(bspec, plan)
    head = bspec.get("head") or OPPOSITE.get(bed_facing, "north")
    bx0, by0, bx1, by1 = bed_rect
    head_rect = {
        "north": (bx0, by0, bx1, by0 + HEAD_LEN), "south": (bx0, by1 - HEAD_LEN, bx1, by1),
        "west": (bx0, by0, bx0 + HEAD_LEN, by1), "east": (bx1 - HEAD_LEN, by0, bx1, by1),
    }[head]

    # 家具
    # 転倒防止策（measure.py）: strong = 倒れない、weak = 倒れる範囲を高さの半分に、none = 対策なし
    furniture = []
    for spec in layout["furniture"]:
        rect, facing, room, where = place(spec, plan)
        level = spec.get("measure") or "none"
        reach = 0 if level == "strong" else spec["height"] * (WEAK_FACTOR if level == "weak" else 1.0)
        fr = fall_rect(rect, facing, reach, plan.box_m(room) if room else None) if reach > 0 else None
        furniture.append({"name": spec["name"], "where": where, "facing": facing, "measure": level,
                          "measure_types": spec.get("measure_types") or [],
                          "height": spec["height"], "rect": rect, "fall": fr})

    doors = [it for it in items if it["type"] == "door"]
    fixtures = np.zeros((grid.ny, grid.nx), dtype=bool)
    for it in items:
        if it["type"] == "fixture":
            fixtures |= grid.mask(plan.box_m(it))
    standing = fixtures.copy()
    for f in furniture:
        standing |= grid.mask(f["rect"])

    def obstacles(fallen):
        m = standing.copy()
        for f in fallen:
            if f["fall"]:
                m |= grid.mask(f["fall"])
        return m

    # 経路の出発点と目的地
    bed_mask = grid.mask(bed_rect)
    exit_room = plan.find(layout["exit_room"], "room")
    exit_door = plan.find(layout["exit_door"], "door")
    exit_goal = grid.mask(plan.box_m(exit_room)) & grid.dilate(grid.mask(plan.box_m(exit_door)), 1)
    if not exit_goal.any():
        exit_goal = grid.mask(plan.box_m(exit_room))
    targets = [("玄関", exit_goal)]
    balconies = layout.get("balcony_room") or []
    if isinstance(balconies, str):
        balconies = [balconies]
    balcony_goal = None
    if balconies:
        balcony_goal = np.any([grid.mask(plan.box_m(plan.find(b, "room"))) for b in balconies], axis=0)
        targets.append(("バルコニー", balcony_goal))

    item_pts = []
    item_keys = {it["name"]: it.get("key") for it in layout["items"]}
    for it in layout["items"]:
        if "at_m" in it:
            x, y = it["at_m"]
            room = plan.room_at(x, y)
            item_pts.append((it["name"], room["label"] if room else "（部屋の外）", x, y))
        else:
            R = plan.box_m(plan.find(it["room"], "room"))
            fx, fy = it["at"]
            item_pts.append((it["name"], it["room"], R[0] + fx * (R[2] - R[0]), R[1] + fy * (R[3] - R[1])))
    targets += [(name, grid.near(x, y, REACH)) for name, _, x, y in item_pts]

    # 経路探索：ふだん／全部倒れた場合／1つずつ倒れた場合
    paths = {}
    blocked_paths = {}  # 地震後に通れなくなった経路（ふだんの経路を描いて、ふさがれた地点を示す）
    route_results = {}
    fallen_mask = obstacles(furniture)
    for tname, goal in targets:
        d_normal, normal_path = grid.route(obstacles([]), bed_mask, goal)
        d_fall, path = grid.route(fallen_mask, bed_mask, goal)
        paths[tname] = path
        if d_fall is None and normal_path:
            # ベッドの上（出発地点）は除き、経路が倒れた家具に最初にぶつかる地点
            hit = next((p for p in normal_path if fallen_mask[p] and not bed_mask[p]), None)
            blocked_paths[tname] = (normal_path, hit)
        res = {"ふだんの距離_m": d_normal, "地震後に到達できる": d_fall is not None, "地震後の距離_m": d_fall}
        if d_fall is None and d_normal is not None:
            res["ふさいでいる家具"] = [f["name"] for f in furniture
                                 if grid.route(obstacles([f]), bed_mask, goal)[0] is None] or ["複数の家具の組み合わせ"]
        route_results[tname] = res

    # a. 寝る位置  b. ドア
    checks_furniture = []
    for f in furniture:
        bed_ov = rect_overlap(f["fall"], bed_rect) if f["fall"] else None
        door_hits = [d["label"] for d in doors if f["fall"] and rect_overlap(f["fall"], plan.box_m(d))]
        checks_furniture.append({
            "家具": f["name"], "設置場所": f["where"], "倒れる向き": DIR_JA[f["facing"]],
            "転倒防止策": {"strong": "固定済み（倒れにくい。判定では倒れない想定）",
                       "weak": "一部対策済み（倒れる範囲を半分として計算）", "none": "なし"}[f["measure"]] + (f"：{'・'.join(f['measure_types'])}" if f["measure_types"] else ""),
            "高さ_m": f["height"], "設置範囲_m": r2(f["rect"]), "倒れる範囲_m": r2(f["fall"]) if f["fall"] else None,
            "a_寝る位置にかかる": bed_ov is not None,
            "a_ベッドに重なる面積_m2": round(rect_area(bed_ov), 2),
            "a_頭側にかかる": bool(f["fall"]) and rect_overlap(f["fall"], head_rect) is not None,
            "b_ふさぐドア": door_hits,
        })

    items_result = []
    for name, room, x, y in item_pts:
        buried_by = [f["name"] for f in furniture if f["fall"] and
                     f["fall"][0] <= x <= f["fall"][2] and f["fall"][1] <= y <= f["fall"][3]]
        items_result.append({"名前": name, "部屋": room, "位置_m": [round(x, 2), round(y, 2)],
                             "下敷きになる": buried_by, **route_results[name]})

    exit_ok = route_results["玄関"]["地震後に到達できる"]
    result = {
        "前提": {
            "方角": "画像の上を北とみなす（図面に方位記号なし）",
            "賃貸": layout.get("rental", True),
            "グリッド_m": CELL, "通行に必要な障害物からの距離_m": CLEARANCE, "手が届く距離_m": REACH,
            "倒れる範囲": "家具の正面方向に高さ分だけ伸ばした長方形（部屋の枠で切る）。"
                     "転倒防止策が「固定済み」の家具は倒れない想定、「一部対策済み」の家具は高さの半分として計算（簡易的な想定）",
            "縮尺": plan.scale_info,
            "部屋のつながり": grid.link_notes,
            **({"無視したつながり": grid.link_warnings} if grid.link_warnings else {}),
        },
        "寝る位置": {"場所": bed_where, "範囲_m": r2(bed_rect), "頭の向き": DIR_JA[head]},
        "家具ごとの判定": checks_furniture,
        "c_玄関への避難経路": route_results["玄関"],
    }
    if "バルコニー" in route_results:
        result["d_バルコニーへの避難経路"] = {**route_results["バルコニー"], "玄関がふさがれているか": not exit_ok}
    result["e_備蓄品・懐中電灯"] = items_result

    # f. 階段が使えない場合（複数階のとき）：寝る階で逃げ場（バルコニー）があるか
    if grid.portals:
        stairs = [r for r in plan.rooms() if "階段" in r["label"]]
        on_stairs = sorted({f["name"] for f in furniture for st in stairs
                            if f["fall"] and rect_overlap(f["fall"], plan.box_m(st))})
        bed_room = plan.room_at((bed_rect[0] + bed_rect[2]) / 2, (bed_rect[1] + bed_rect[3]) / 2)
        f_res = {"寝る位置の部屋": bed_room["label"] if bed_room else None, "階段に倒れてくる家具": on_stairs}
        if balcony_goal is not None:
            d_nb, _ = grid.route(fallen_mask, bed_mask, balcony_goal, use_portals=False)
            f_res.update({"階段を使わずにバルコニーへ逃げられる": d_nb is not None, "距離_m": d_nb})
        else:
            f_res["階段を使わずにバルコニーへ逃げられる"] = False
        result["f_階段が使えない場合"] = f_res

    # g. 火災への備え  h. 持ち出し袋・靴（設備・防災用品を1つでも置いたときだけ。置いていなければ結果は従来どおり）
    equipment = []
    for it in layout.get("equipment") or []:
        x, y = it["at_m"]
        room = plan.room_at(x, y)
        equipment.append({**it, "x": x, "y": y, "room": room["label"] if room else "（部屋の外）"})
    bags = [r for r in items_result if item_keys.get(r["名前"]) == "bag"]
    if equipment or bags:
        result.update(equipment_checks(plan, grid, obstacles([]), fallen_mask, bed_mask, bed_rect, exit_goal,
                                       furniture, equipment, bags, route_results["玄関"], layout))
    ctx = {"plan": plan, "grid": grid, "bed_rect": bed_rect, "head_rect": head_rect, "furniture": furniture,
           "item_pts": item_pts, "paths": paths, "blocked_paths": blocked_paths, "equipment": equipment}
    return result, ctx


def equipment_checks(plan, grid, normal_mask, fallen_mask, bed_mask, bed_rect, exit_goal, furniture, equipment, bags,
                     exit_route, layout):
    """消火器・住宅用火災警報器・分電盤・元栓（g）と、非常持ち出し袋・靴（h）の判定"""
    from equipment import alarm_status, extinguisher_status

    def reach(src, goal):
        dn, _ = grid.route(normal_mask, src, goal)
        df = grid.route(fallen_mask, src, goal)[0] if dn is not None else None
        return dn, df

    def buried(x, y):
        return [f["name"] for f in furniture if f["fall"] and f["fall"][0] <= x <= f["fall"][2] and f["fall"][1] <= y <= f["fall"][3]]

    def by(key):
        return [e for e in equipment if e.get("key") == key]

    # 火元：コンロ（キッチン）の設備の枠のまわり。なければ台所の部屋
    stoves = [it for it in plan.items if it["type"] == "fixture" and re.search("コンロ|キッチン", it["label"])]
    if stoves:
        fire_src = np.any([grid.dilate(grid.mask(plan.box_m(st)), 2) for st in stoves], axis=0)  # コンロの前（20cm）
        fire_name = "・".join(st["label"] for st in stoves)
    else:
        kit = [r for r in plan.rooms() if re.search(r"キッチン|台所|(^|:)L?D?K", r["label"])]
        fire_src = np.any([grid.mask(plan.box_m(r)) for r in kit], axis=0) if kit else None
        fire_name = "・".join(r["label"] for r in kit) if kit else None

    exts = []
    for e in by("extinguisher"):
        goal = grid.near(e["x"], e["y"], REACH)
        # 火元からの距離は、消火器のすぐ前（30cm 以内）まで歩く距離で数える（手が届く範囲で数えると近すぎる所が 0m になるため）
        fn, ff = reach(fire_src, grid.near(e["x"], e["y"], 0.3)) if fire_src is not None else (None, None)
        bn, bf = reach(bed_mask, goal)
        under = buried(e["x"], e["y"])
        # 距離の区切り（EXT_CLOSE・EXT_FAR）は出典のある数字ではなく、このアプリの目安。文言は断定しない
        dist_kind = ("不明" if fire_src is None or fn is None
                     else "近い" if fn < EXT_CLOSE else "遠い" if fn > EXT_FAR else "ほどよい")
        dist_note = ("火元が見つかりません（コンロ・キッチンの枠がない）" if fire_src is None
                     else "火元から行けません（枠や部屋のつながりを確認）" if fn is None
                     else "コンロのすぐ横だと、火が出たときに取りにくいことがあります。少し離れた所に置くことも考えてみてください（目安）" if dist_kind == "近い"
                     else "火元から少し遠いかもしれません。火が出たときにすぐ取りに行ける所か、確かめてみてください（目安）" if dist_kind == "遠い"
                     else "火元から取りに行きやすそうな距離です（目安）")
        exts.append({"名前": e["name"], "部屋": e["room"], "火元": fire_name, "火元からの距離_m": fn,
                     "火元からの距離の目安": dist_kind, "火元からの距離の評価": dist_note,
                     "地震後に火元から取りに行ける": ff is not None and not under,
                     "寝る位置からの距離_m": bn, "地震後に寝る位置から取りに行ける": bf is not None and not under,
                     "下敷きになる": under, **extinguisher_status(e.get("label"))})

    # 住宅用火災警報器：寝る位置のある部屋と、寝る部屋が2階以上にあるときの階段
    need = []
    for b in layout.get("all_beds") or [layout["bed"]]:
        r = plan.room_at(*b["center"])
        if r and r["label"] not in [n["場所"] for n in need]:
            need.append({"場所": r["label"], "理由": "寝る位置のある部屋"})
    for st in layout.get("alarm_stairs") or []:
        if st not in [n["場所"] for n in need]:
            need.append({"場所": st, "理由": "階段（寝る部屋が2階以上にあるため）"})
    alarms = by("alarm")
    have = {a["room"] for a in alarms}
    alarm_res = {
        "設置が必要な場所": need,
        "未設置の場所": [n["場所"] for n in need if n["場所"] not in have],
        "警報器": [{"名前": a["name"], "部屋": a["room"], **alarm_status(a.get("label"))} for a in alarms],
        "注意": "設置が必要な場所は市町村の火災予防条例によって異なります（台所などにも必要な地域があります）。"
              "詳しくはお住まいの市町村の消防の案内を確認してください",
    }

    # 分電盤：寝る位置→分電盤→玄関 と 寝る位置→玄関 の差（寄り道）。地震後の経路で計算し、行けなければふだんの経路で
    breakers = []
    for e in by("breaker"):
        goal = grid.near(e["x"], e["y"], REACH)
        bn, bf = reach(bed_mask, goal)
        en, ef = reach(goal, exit_goal)
        after = bf is not None and ef is not None and exit_route["地震後に到達できる"]
        d0 = exit_route["地震後の距離_m"] if after else exit_route["ふだんの距離_m"]
        d1, d2 = (bf, ef) if after else (bn, en)
        detour = round(max(0.0, d1 + d2 - d0), 1) if None not in (d0, d1, d2) else None
        breakers.append({"名前": e["name"], "部屋": e["room"], "地震後に届く": bf is not None and not buried(e["x"], e["y"]),
                         "寝る位置からの距離_m": bn, "玄関へ行く途中からの寄り道_m": detour,
                         "寄り道の計算": "地震後の経路" if after else "ふだんの経路"})

    g = {"消火器": exts, "住宅用火災警報器": alarm_res, "分電盤": breakers,
         "ガスの元栓": [{"名前": e["name"], "部屋": e["room"]} for e in by("gas")],
         "水道の元栓": [{"名前": e["name"], "部屋": e["room"]} for e in by("valve")]}

    # h. 非常持ち出し袋（玄関の近くか・地震後に取りに行けるか）、靴・スリッパ（寝る位置から手が届くか）
    bag_res = []
    for r in bags:
        x, y = r["位置_m"]
        en, _ = grid.route(normal_mask, exit_goal, grid.near(x, y, REACH))
        bag_res.append({"名前": r["名前"], "部屋": r["部屋"], "玄関からの距離_m": en,
                        "玄関の近く": en is not None and en <= BAG_NEAR,
                        "地震後に取りに行ける": r["地震後に到達できる"] and not r["下敷きになる"], "下敷きになる": r["下敷きになる"]})
    shoes = []
    bx0, by0, bx1, by1 = bed_rect
    for e in by("shoes"):
        dd = math.hypot(max(bx0 - e["x"], 0, e["x"] - bx1), max(by0 - e["y"], 0, e["y"] - by1))
        under = buried(e["x"], e["y"])
        shoes.append({"名前": e["name"], "部屋": e["room"], "寝る位置からの距離_m": round(dd, 2),
                      "手が届く": dd <= REACH and not under, "下敷きになる": under})
    return {"g_火災への備え": g,
            "h_持ち出し袋・靴": {"非常持ち出し袋": bag_res, "靴・スリッパ": shoes,
                            "目安": f"持ち出し袋は玄関から {BAG_NEAR:g}m 以内、靴は寝る位置から {REACH:g}m 以内を「近い」とした"}}


def judge(layout: dict, base: Path):
    result, c = judge_core(layout, base)
    draw(c["plan"], c["grid"], c["bed_rect"], c["head_rect"], c["furniture"], c["item_pts"],
         c["paths"], c["blocked_paths"], base / "judge_result.png")
    return result


def geometry(ctx) -> dict:
    """Web の SVG 描画用に、判定の図形を画像ピクセル座標で返す"""
    s = ctx["plan"].ppm

    def px(r):
        return [round(v * s, 1) for v in r] if r else None

    def pts(path):
        return [[round((x + 0.5) * CELL * s, 1), round((y + 0.5) * CELL * s, 1)] for y, x in path]

    return {
        "ppm": round(s, 3),
        "bed": px(ctx["bed_rect"]), "head": px(ctx["head_rect"]),
        "furniture": [{"name": f["name"], "facing": f["facing"], "rect": px(f["rect"]), "fall": px(f["fall"]), "measure": f["measure"]}
                      for f in ctx["furniture"]],
        "routes": {k: pts(v) for k, v in ctx["paths"].items() if v},
        "blocked": {k: {"path": pts(p), "hit": pts([hit])[0] if hit else None}
                    for k, (p, hit) in ctx["blocked_paths"].items()},
        "supplies": [{"name": n, "x": round(x * s, 1), "y": round(y * s, 1)} for n, _, x, y in ctx["item_pts"]],
        "equipment": [{"name": e["name"], "key": e.get("key"), "x": round(e["x"] * s, 1), "y": round(e["y"] * s, 1)}
                      for e in ctx.get("equipment") or []],
    }


# ---------- 描画 ----------

def draw(plan, grid, bed_rect, head_rect, furniture, item_pts, paths, blocked_paths, out_path):
    s = plan.ppm * DRAW_SCALE

    def px(r):
        return [r[0] * s, r[1] * s, r[2] * s, r[3] * s]

    base = plan.image.resize((plan.W * DRAW_SCALE, plan.H * DRAW_SCALE), Image.LANCZOS).convert("RGBA")
    over = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    font = load_font(13)

    for it in plan.items:
        if it["type"] == "fixture":
            d.rectangle(px(plan.box_m(it)), fill=(120, 120, 120, 70))
    d.rectangle(px(bed_rect), fill=(60, 120, 240, 60), outline=(40, 90, 220, 255), width=2)
    d.rectangle(px(head_rect), fill=(60, 120, 240, 90))
    for f in furniture:
        if f["fall"]:
            d.rectangle(px(f["fall"]), fill=(230, 30, 30, 90), outline=(220, 0, 0, 255), width=2)
        d.rectangle(px(f["rect"]), fill=(90, 50, 20, 200))

    route_colors = {"玄関": (0, 170, 60, 255), "バルコニー": (0, 120, 40, 255)}
    for name, path in paths.items():
        if not path:
            continue
        pts = [((x + 0.5) * CELL * s, (y + 0.5) * CELL * s) for y, x in path]
        color = route_colors.get(name, (120, 200, 60, 255))
        d.line(pts, fill=color, width=4 if name in route_colors else 2, joint="curve")

    # ふさがれた経路：ふだんの経路を灰色の破線で描き、ふさがれた地点に ✕
    blocked_marks = []
    for name, (path, hit) in blocked_paths.items():
        pts = [((x + 0.5) * CELL * s, (y + 0.5) * CELL * s) for y, x in path]
        for i in range(0, len(pts) - 1, 2):
            d.line(pts[i:i + 2], fill=(90, 90, 90, 230), width=3)
        if hit:
            hx, hy = (hit[1] + 0.5) * CELL * s, (hit[0] + 0.5) * CELL * s
            blocked_marks.append((hx, hy))
            r = 16
            d.ellipse([hx - r - 4, hy - r - 4, hx + r + 4, hy + r + 4], fill=(255, 255, 255, 230))
            for w, col in ((11, (255, 255, 255, 255)), (7, (200, 0, 120, 255))):  # 白いふち + 濃いマゼンタ
                d.line([hx - r, hy - r, hx + r, hy + r], fill=col, width=w)
                d.line([hx - r, hy + r, hx + r, hy - r], fill=col, width=w)

    for name, _, x, y in item_pts:
        cx, cy = x * s, y * s
        d.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=(255, 150, 0, 255), outline=(0, 0, 0, 255))

    img = Image.alpha_composite(base, over)
    t = ImageDraw.Draw(img)

    def label(xy, text, color):
        tb = t.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        x, y = min(xy[0], img.width - tw - 6), xy[1]
        t.rectangle([x, y, x + tw + 4, y + th + 4], fill=color)
        t.text((x + 2, y + 2 - tb[1]), text, fill="white", font=font)

    label((bed_rect[0] * s + 2, bed_rect[3] * s - 20), "ベッド", (40, 90, 220))
    for f in furniture:
        label((f["rect"][0] * s, f["rect"][1] * s - 18), f"{f['name']}（倒れる範囲）", (200, 0, 0))
    for name, _, x, y in item_pts:
        label((x * s + 9, y * s - 8), name, (220, 120, 0))
    for name, path in paths.items():
        if path and name in route_colors:
            y, x = path[-1]
            label(((x + 0.5) * CELL * s + 6, (y + 0.5) * CELL * s), f"経路→{name}", route_colors[name][:3])
    for name, (path, _) in blocked_paths.items():
        y, x = path[-1]
        label(((x + 0.5) * CELL * s + 6, (y + 0.5) * CELL * s), f"✕ {name}へ行けない", (70, 70, 70))
    # 同じ地点で複数の経路がふさがれることが多いので、地点ごとに1つだけラベルを付ける
    for hx, hy in dict.fromkeys((round(x), round(y)) for x, y in blocked_marks):
        label((hx + 24, hy - 10), "通行不可", (200, 0, 120))

    # 凡例
    ly = 6
    for text, color in [("倒れる範囲", (220, 0, 0)), ("避難経路", (0, 170, 60)),
                        ("ふさがれた経路（ふだんの道）", (90, 90, 90)), ("✕ 通行不可の地点", (200, 0, 120)),
                        ("ベッド（濃い所が頭側）", (40, 90, 220)), ("備蓄品・懐中電灯", (220, 120, 0)),
                        ("設備（障害物）", (120, 120, 120))]:
        t.rectangle([6, ly, 18, ly + 12], fill=color)
        t.text((22, ly - 2), text, fill=color, font=font)
        ly += 18
    img.convert("RGB").save(out_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("layout", nargs="?", default="layout_test.json")
    parser.add_argument("--rooms", help="区画 JSON を差し替える（layout の rooms_json より優先）")
    args = parser.parse_args()
    layout_path = Path(args.layout)
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    if args.rooms:
        layout["rooms_json"] = args.rooms
    else:
        # 手直し版（*_fixed.json）があればそちらを使う
        p = Path(layout["rooms_json"])
        fixed = layout_path.parent / p.with_name(p.stem + "_fixed.json")
        if fixed.exists():
            layout["rooms_json"] = str(fixed.relative_to(layout_path.parent))
    print(f"区画 JSON: {layout['rooms_json']}")
    result = judge(layout, layout_path.parent)
    out = layout_path.parent / "judge_result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"保存: {out} / judge_result.png")


if __name__ == "__main__":
    main()
