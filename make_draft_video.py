"""
応募動画（90秒以内）を作る。?demo=1 を Playwright で自動操作して録画し、場面ごとに切り出して編集する

  python make_draft_video.py                → 録画 → 編集（draft_video_v4.mp4 と draft_video_v4_scenes.txt）
  python make_draft_video.py --edit         → 録画はせず、前回の録画（screenshots/draft/）から編集だけやり直す

本番の写真を使うとき（省くと test_photos/ の仮の画像）:
  --fridge-after  冷蔵庫の対策後の写真（場面5で判定する）
  --fridge-before 冷蔵庫の対策前の写真（省略可。渡すと、場面5で「対策前の判定 → 写真を差し替え → 対策後の判定」を見せる）
  --stock         備蓄品の写真（場面3で読み取る。玄関の非常食の置き場所）
  --water / --bag 玄関の水・寝室の袋の写真（画面には映さないが、日数と判定・助言に効く）
  --prepare       録画の前に、保存済みの結果がない写真と助言だけ、1件ずつ Gemini に作らせて保存する（無料枠を使う）。
                  成功したものはすぐ保存する。途中で失敗したら録画せずに止まり、済んだもの・残りを一覧で表示する。
                  同じ引数でもう一度実行すると、保存済みを飛ばして残りだけ送る

・サーバー（python app.py）を起動しておく。録画は ?demo=1 なので Gemini は呼ばない（保存済みの結果を使う）
・画面に映る写真（冷蔵庫・備蓄品）は、本物の写真で Gemini を通した保存済みの結果が必要（なければ止まる。--prepare で作れる）
・画面の構成：上 1920×960 にアプリの画面（要所はズーム）、下 120px は字幕の帯（字幕が画面に重ならない）
・録画は表示倍率 2（3840×2160）。寄るときは高い解像度のまま切り抜くので、文字がぼけない
・編集：録画（webm）を ffmpeg でコマに分け、Pillow で切り抜き・拡大・字幕を合成して、ffmpeg（imageio-ffmpeg）で mp4 にする
・出力はすべて git に入れない（.gitignore）
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

import take_screenshots as ts
from mapgen import font as jp_font

ROOT = Path(__file__).parent
WORK = ROOT / "screenshots" / "draft"
CACHE = ROOT / "webdata" / "cache"
OUT_MP4 = ROOT / "draft_video_v4.mp4"
OUT_LIST = ROOT / "draft_video_v4_scenes.txt"
W, H, FPS = 1920, 1080, 30
SCALE = 2                   # 録画の表示倍率（画面の座標は 1920×1080 のまま、録画は 3840×2160）
CW, CH = 1920, 960          # アプリの画面を置く領域（下の 120px は字幕の帯）
BAND_LABEL = 150            # 補足の行がある場面の字幕の帯の高さ
BG = (24, 27, 35)           # 帯・余白の色
FULL = (0, 0, W, H)
PHOTOS = ROOT / "test_photos"
FRIDGE_NAME = "冷蔵庫"      # 写真の判定の保存結果の鍵に入る家具の名前（app.js のパレット）


# ---------- 写真と保存済みの結果 ----------
def photo_id(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]  # app.py の写真の ID と同じ


def saved_result(kind, paths):
    """app.py と同じ鍵で、写真（1枚または複数）の保存済みの判定（measure）・読み取り（stock）を探す。なければ None"""
    ids = sorted(photo_id(p) for p in paths)
    if kind == "measure":
        key = hashlib.sha256(json.dumps([ids, FRIDGE_NAME], ensure_ascii=False).encode()).hexdigest()[:16]
    else:
        key = hashlib.sha256(json.dumps(["stock", ids]).encode()).hexdigest()[:16]
    f = CACHE / f"{kind}_{key}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def check_photos(ph, need_saved=True):
    """画面に映る写真は保存済みの Gemini の結果が必要。映らない写真は、なければ仮の読み取りになる（警告だけ）"""
    rows, missing = [], []
    items = [("冷蔵庫（対策後）", "measure", ph["fridge_after"], True), ("備蓄品（画面で読み取る）", "stock", ph["stock"], True),
             ("玄関の水（画面に映さない）", "stock", ph["water"], False), ("寝室の袋（画面に映さない）", "stock", ph["bag"], False)]
    if ph["fridge_before"]:
        items.insert(0, ("冷蔵庫（対策前）", "measure", ph["fridge_before"], True))
    for label, kind, paths, on_camera in items:
        if not paths:  # 置かない（--water none など）
            continue
        for path in paths:
            if not Path(path).exists():
                raise SystemExit(f"写真が見つかりません：{label} {path}")
        r = saved_result(kind, paths)
        state = (f"保存済み（Gemini {r.get('model')}" + (f"・{r.get('level')}" if kind == "measure" else "") + "）") if r else "保存済みなし"
        rows.append(f"{label}：{'・'.join(Path(p).name for p in paths)} → {state}")
        if not r:
            missing.append((label, on_camera))
    for row in rows:
        print("  " + row)
    if need_saved and any(on for _, on in missing):
        raise SystemExit("画面に映る写真に保存済みの Gemini の結果がありません："
                         + "、".join(l for l, on in missing if on)
                         + "\n  → 先に --prepare を付けて実行するか、通常モード（http://127.0.0.1:8765/）で同じ写真を判定・読み取りしてください")
    if need_saved:
        for label, _ in missing:
            print(f"  ※ {label} は保存済みがないので、デモでは仮の読み取りになります（日数・助言に効きます）")
    return rows


# ---------- 録画の道具 ----------
def rect_of(page, selector):
    b = page.locator(selector).first.bounding_box()
    return [b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]]


def rect_js(page, js):
    """JS で要素を探し、画面上の四角 [x0, y0, x1, y1] を返す"""
    r = page.evaluate("(f) => { const el = (eval(f))(); if (!el) return null;"
                      " const r = el.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }", js)
    if r is None:
        raise SystemExit(f"ズームの目標が見つかりません: {js[:80]}")
    return r


def union(*rs):
    return [min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)]


def img_rect(page, x0, y0, x1, y1):
    """間取り画像の座標の四角 → 画面の四角"""
    a, b = ts.to_client(page, x0, y0), ts.to_client(page, x1, y1)
    return [a[0], a[1], b[0], b[1]]


def svg_rect(page, sid, x0, y0, x1, y1):
    """比べる画面の左右の間取り（SVG）で、画像の座標の四角 → 画面の四角"""
    return page.evaluate("""([sid, x0, y0, x1, y1]) => {
        const svg = document.getElementById(sid), m = svg.getScreenCTM();
        const f = (x, y) => { const p = svg.createSVGPoint(); p.x = x; p.y = y; return p.matrixTransform(m); };
        const a = f(x0, y0), b = f(x1, y1); return [a.x, a.y, b.x, b.y]; }""", [sid, x0, y0, x1, y1])


def ease_move(page, sx, sy, tx, ty, steps, wait, ms):
    page.mouse.move(sx, sy)
    page.mouse.down()
    for i in range(1, steps + 1):
        u = i / steps
        u = u * u * (3 - 2 * u)  # ゆっくり動き出して、ゆっくり止まる
        page.mouse.move(sx + (tx - sx) * u, sy + (ty - sy) * u)
        wait(ms)
    page.mouse.up()


LAST_OBJ = "() => { const o = state.objects[state.objects.length - 1]; return [o.cx, o.cy]; }"


# 録画には本物のマウスポインターが映らないので、画面の中に矢印を描く（動いている間だけ見え、押すと輪が広がる）
FAKE_CURSOR = r"""(() => { const mk = () => {
  if (document.getElementById('fakeCursor')) return;
  const c = document.createElement('div'); c.id = 'fakeCursor';
  c.innerHTML = '<svg width="30" height="36" viewBox="0 0 28 34"><path d="M3 2 L3 26 L9 20.5 L13.5 31 L18 29 L13.5 18.8 L22 18.8 Z" fill="#111" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>';
  c.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;opacity:0;transition:opacity .25s';
  const ring = document.createElement('div');
  ring.style.cssText = 'position:fixed;left:0;top:0;width:40px;height:40px;margin:-20px 0 0 -20px;border:3px solid rgba(37,99,235,.9);border-radius:50%;z-index:2147483646;pointer-events:none;opacity:0';
  document.documentElement.append(c, ring);
  let t = null;
  const show = (x, y) => { c.style.transform = `translate(${x - 3}px, ${y - 2}px)`; c.style.opacity = 1;
    clearTimeout(t); t = setTimeout(() => (c.style.opacity = 0), 1400); };
  for (const ev of ['mousemove', 'pointermove', 'dragover']) window.addEventListener(ev, (e) => show(e.clientX, e.clientY), true);
  window.addEventListener('mousedown', (e) => { show(e.clientX, e.clientY);
    ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px';
    ring.animate([{ opacity: 1, transform: 'scale(.4)' }, { opacity: 0, transform: 'scale(1.3)' }], { duration: 450 }); }, true);
}; if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mk); else mk(); })();"""

# 場面2：Gemini の読み取った枠を1つずつ浮かび上がらせる（部屋 → ドア・窓 → 設備の順。録画のための演出で、アプリは変えない）
HIDE_BOXES = "() => { const s = document.createElement('style'); s.id = 'revealHide';"              " s.textContent = '#plan g.box { opacity: 0; }'; document.head.appendChild(s); }"
REVEAL_BOXES = """() => {
  const all = [...document.querySelectorAll('#plan g.box')];
  const top = (g) => g.getBBox().y;
  const rooms = all.filter((g) => g.classList.contains('room')).sort((a, b) => top(a) - top(b));
  const doors = all.filter((g) => g.classList.contains('door') || g.classList.contains('window')).sort((a, b) => top(a) - top(b));
  const rest = all.filter((g) => !rooms.includes(g) && !doors.includes(g)).sort((a, b) => top(a) - top(b));
  let t = 0;
  const show = (g, step) => { setTimeout(() => { g.style.transition = 'opacity .3s'; g.style.opacity = 1; }, t); t += step; };
  rooms.forEach((g) => show(g, 300)); doors.forEach((g) => show(g, 90)); rest.forEach((g) => show(g, 60));
  setTimeout(() => document.getElementById('revealHide')?.remove(), t + 400);
  return t + 400; }"""


def new_context(browser, **kw):
    return browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=SCALE, **kw)


def placements(ph):
    """置く家具・備蓄・設備（take_screenshots.py の PLACEMENTS が元）。実際の配置に合わせて変える：
    水の写真を渡さない（--water none）ときは水の置き場所を置かない（水は備蓄品の写真に一緒に写っている）。
    --alarm のときは洋室に火災警報器を置く（写真なし＝製造年は不明）"""
    out = [p for p in ts.PLACEMENTS if not (p[0] == "water" and not ph["water"])
           and not (p[0] == "light" and ph.get("no_light"))]
    if ph.get("alarm"):
        out.append(("alarm", ts.ALARM_XY, None))
    return out


def direct_positions(browser, places):
    """take_screenshots.py と同じ置き方（目的地に直接落とす）で置いたときの位置を、録画しない画面で測る。
    保存済みの助言は、この位置での判定結果から作ったものなので、録画でも同じ位置に置く"""
    ctx = new_context(browser)
    page = ctx.new_page()
    page.goto(f"{ts.BASE_URL}/?demo=1")
    ts.load_and_fix(page, shots=False)
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    stage = page.locator("#stage").bounding_box()
    pos = []
    for key, (ix, iy), action in places:
        cx, cy = ts.to_client(page, ix, iy)
        page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage", target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
        if action:
            page.click(f"#{action}")
        page.wait_for_timeout(150)
        pos.append(page.evaluate(LAST_OBJ))
    ctx.close()
    ts.reset_sample()
    return pos


def place_slowly(page, key, img_xy, action, final, wait, slow=False, mark=None, rects=None):
    """パレットから間取りの右端（壁の外の空いた所）に置き、ポインターでゆっくり final（画像の座標）まで運ぶ。
    （パレットからのドラッグは HTML5 のドラッグ＆ドロップで、録画には動きが映らないため。
     家具を動かす操作はポインターの移動量だけ動くので、落とした直後の位置から final までの差だけ動かす）
    slow：寄って見せる家具（置いてから少し待ち、ゆっくり運び、向きを変えたあとも少し待つ）"""
    stage = page.locator("#stage").bounding_box()
    sx, sy = ts.to_client(page, 470, img_xy[1])
    page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage",
                       target_position={"x": sx - stage["x"], "y": sy - stage["y"]})
    wait(700 if slow else 250)
    o = page.evaluate(LAST_OBJ)
    a, b = ts.to_client(page, *o), ts.to_client(page, *final)
    tx, ty = sx + (b[0] - a[0]), sy + (b[1] - a[1])
    if mark:
        mark("drag_a")
    ease_move(page, sx, sy, tx, ty, 30 if slow else 26, wait, 38 if slow else 22)
    if mark:
        mark("drag_b")
    if action and slow:  # 回転ボタンまでポインターをゆっくり運んで押す（回転は 0.3 秒のアニメーション）
        wait(250)
        facing0 = page.evaluate("() => state.objects[state.objects.length - 1].facing")
        page.evaluate(f"document.getElementById('{action}').scrollIntoView({{block: 'center'}})")  # 下の帯に隠れないよう中ほどへ
        wait(200)
        b = page.locator(f"#{action}").bounding_box()
        bx, by = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        if rects is not None:
            rects[f"rot_{key}"] = union([tx - 45, ty - 45, tx + 45, ty + 45], [b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]])
        for i in range(1, 25):
            u = smooth(i / 24)
            page.mouse.move(tx + (bx - tx) * u, ty + (by - ty) * u)
            wait(30)
        wait(200)
        if mark:
            mark("click")
        page.mouse.down()
        wait(90)
        page.mouse.up()  # 同じボタンの上で押して離す＝クリック
        wait(100)
        if page.evaluate("() => state.objects[state.objects.length - 1].facing") == facing0:
            raise SystemExit(f"回転ボタン（#{action}）を押せていません（ボタンの位置 {bx:.0f}, {by:.0f}）")
    elif action:
        wait(150)
        page.click(f"#{action}")
    wait(900 if slow else 250)
    return [min(sx, tx), min(sy, ty), max(sx, tx), max(sy, ty)]


def attach_photo(page, selector, photos, wait_sel):
    """写真（1枚または複数）を付け、全部の縮小画像が出るまで待つ"""
    page.set_input_files(selector, [str(p) for p in photos])
    page.wait_for_function(f"document.querySelectorAll('{wait_sel}').length >= {len(photos)}")


def read_stock_at(page, img_xy, photos):
    """画面に映さない置き場所の備蓄品の写真を読み取る（ts.read_stock の複数枚版）"""
    page.mouse.click(*ts.to_client(page, *img_xy))
    page.wait_for_selector("#stockBox:not([hidden])")
    attach_photo(page, "#stockInput", photos, "#stockPhotos .ph img")
    page.click("#stockReadBtn")
    page.wait_for_function("document.querySelector('#stockReadBtn').textContent.indexOf('読み取っています') < 0", timeout=400_000)
    page.wait_for_selector("#stockItems table", timeout=400_000)
    page.wait_for_timeout(400)


def advice_para(page):
    """助言の一つ目の対策：「1.」で始まる見出しから、次の見出し（または区切り線）の手前まで。
    前の段落の行が入らず、下が切れないように、前後の要素との間で上下の端を決める"""
    return page.evaluate("""() => {
        const els = [...document.querySelectorAll('#adviceBody > *')];
        let i = els.findIndex(e => /^H[1-6]$/.test(e.tagName) && /^\\s*1[\\.．]/.test(e.textContent));
        if (i < 0) i = els.findIndex(e => /^\\s*1[\\.．]/.test(e.textContent) && e.getBoundingClientRect().height < 60);
        if (i < 0) return null;
        let j = i + 1;
        while (j < els.length && !/^(H[1-6]|HR)$/.test(els[j].tagName)) j++;
        const part = els.slice(i, j).map(e => e.getBoundingClientRect());
        const prev = i > 0 ? els[i - 1].getBoundingClientRect().bottom : part[0].top - 30;
        const next = j < els.length ? els[j].getBoundingClientRect().top : part[part.length - 1].bottom + 30;
        const body = document.getElementById('adviceBody').getBoundingClientRect();
        const top = Math.max(part[0].top - 14, prev + 2), bottom = Math.min(part[part.length - 1].bottom + 14, next - 2);
        return [body.left - 6, top, body.right + 6, bottom, els[i].textContent.slice(0, 60)]; }""")


def run_flow(page, ph, finals, wait, scroll, mark=None, rects=None, marks=None):
    """録画（mark あり）と --prepare（mark なし）で同じ操作。録画のときだけ、場面の印とズームの目標を記録する"""
    rec = mark is not None
    mark = mark or (lambda name: None)
    rects = {} if rects is None else rects
    marks = {} if marks is None else marks

    # 場面2：読み込み → Gemini の枠が1つずつ浮かぶ → K を選ぶ（つまみが東の壁）→ ゆっくりドラッグ → 玄関の右の辺
    mark("s2_a")
    wait(500)
    if rec:
        page.evaluate(HIDE_BOXES)
    page.click("#sampleBtn")
    page.wait_for_selector("g.box", state="attached")
    mark("s2_boxes")
    if rec:
        wait(page.evaluate(REVEAL_BOXES))
    mark("s2_revealed")
    wait(500 if rec else 300)
    rects["plan"] = img_rect(page, 0, 0, 492, 1176)
    page.locator("#itemList li").filter(
        has=page.locator("xpath=self::li[normalize-space(text())='K']")).first.click()
    mark("s2_ksel")
    h = page.locator("rect.handle").nth(ts.HANDLES.index("e")).bounding_box()
    sx, sy = h["x"] + h["width"] / 2, h["y"] + h["height"] / 2
    tx, _ = ts.to_client(page, ts.S1K(1.6, 0)[0], 0)
    rects["k_area"] = img_rect(page, *ts.S1K(-0.2, 0.8), *ts.S1K(3.4, 4.6))  # K の枠全体と東の壁のつまみ
    wait(1800 if rec else 200)
    mark("s2_drag_a")
    ease_move(page, sx, sy, tx, sy, 60 if rec else 12, wait, 25 if rec else 15)
    mark("s2_drag_b")
    wait(700 if rec else 200)
    ts.drag_handle(page, "玄関", "e", ts.S1K(2.0, 0)[0])  # 靴箱 SB の東の外壁まで
    wait(800 if rec else 200)
    mark("s2_b")

    # 場面3：家具と備蓄を置く（ベッドと冷蔵庫は寄ってゆっくり。残りは映さない）→ 備蓄品の写真を読み取る
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    wait(300)
    mark("s3_a")
    for i, ((key, xy, action), final) in enumerate(zip(placements(ph), finals)):
        slow = rec and key in ("bed", "fridge")
        if i == 2:
            mark("s3_rest_a")
        if slow:
            mark(f"s3_{key}_a")
        path = place_slowly(page, key, xy, action, final, wait, slow=slow,
                            mark=(lambda n, k=key: mark(f"s3_{k}_{n}")) if slow else None, rects=rects)
        if slow:
            mark(f"s3_{key}_b")
            rects[f"move_{key}"] = path
    wait(1600 if rec else 0)  # ポインターが消えてから「全部置き終わった状態」を撮る
    mark("s3_placed")
    wait(800 if rec else 0)
    page.mouse.click(*ts.to_client(page, *ts.FOOD_XY))
    page.wait_for_selector("#stockBox:not([hidden])")
    scroll("document.querySelector('#stockBox').offsetTop - 120")
    wait(300)
    mark("s3_stock")
    attach_photo(page, "#stockInput", ph["stock"], "#stockPhotos .ph img")
    wait(600)
    page.click("#stockReadBtn")
    page.wait_for_function("document.querySelector('#stockReadBtn').textContent.indexOf('読み取っています') < 0", timeout=400_000)
    page.wait_for_selector("#stockItems table", timeout=400_000)
    scroll("document.querySelector('#stockBox').offsetTop - 120")
    wait(400)
    mark("s3_read")
    # 期限が「不明」の品があり、その理由の注意書きが出ているときは、注意書きを切り抜きから外す（表だけ）
    note_unknown = page.evaluate("""() => document.querySelectorAll('#stockMeta > div').length > 1 &&
        [...document.querySelectorAll('#stockItems input[data-k=expiry]')].some((i) => i.value.trim() === '不明')""")
    rects["stock_table"] = rect_of(page, "#stockItems") if note_unknown else         union(rect_of(page, "#stockMeta"), rect_of(page, "#stockItems"))
    marks["stock_note_cut"] = note_unknown
    wait(2500 if rec else 200)
    mark("s3_b")
    marks["stock_src"] = page.inner_text("#stockMeta")
    # 水・寝室の袋も読み取っておく（録画には使わない。--verify と同じ配置にして、保存済みの助言と一致させる）
    for xy, photos in ((ts.WATER_XY, ph["water"]), (ts.LIGHT_XY, ph["bag"])):
        if photos:
            read_stock_at(page, xy, photos)
    # 対策前の写真（あれば）：冷蔵庫に付けて判定しておく（場面5の最初に結果を見せる）
    if ph["fridge_before"]:
        page.mouse.click(*ts.to_client(page, *ts.FRIDGE_XY))
        page.wait_for_selector("#measureBox:not([hidden])")
        attach_photo(page, "#photoInput", ph["fridge_before"], "#photoList .ph img")
        page.wait_for_timeout(300)
        page.click("#analyzeBtn")
        page.wait_for_selector("#measureResult .m-head", timeout=400_000)
        marks["before_src"] = page.inner_text("#measureResult")

    # 場面1の素材：判定前の間取り（家具を置いた状態）
    page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
    scroll("0")
    wait(1900 if rec else 100)  # ポインターが消えるのを待つ
    mark("s1_a")
    rects["plan_only"] = img_rect(page, 0, 40, 492, 1176)
    wait(1500 if rec else 100)

    # 場面4：判定（対策前）→ 冷蔵庫が倒れる所 → カード「玄関へ行けない」（2秒止める）→ 地震後に使える備蓄
    page.hover("#judgeBtn")
    mark("s4_a")
    rects["corridor"] = img_rect(page, *ts.S1K(-0.9, -0.3), *ts.S1K(2.6, 4.7))
    wait(700 if rec else 100)
    page.click("#judgeBtn")
    mark("s4_click")
    wait(6800)
    mark("s4_anim_b")
    for y in range(0, 381, 20):  # 「地震後に使える備蓄」と「玄関へ避難」のカードが両方見える所まで下へ
        scroll(str(y))
        wait(30)
    wait(400)
    mark("s4_cards")
    rects["card_entr"] = rect_js(page, "() => [...document.querySelectorAll('#judgeCards .rcard')]"
                                       ".find(e => e.textContent.includes('玄関へ避難'))")
    rects["stockcard"] = rect_js(page, "() => document.querySelector('#judgeCards .stockcard .sc-grid')")
    wait(3600 if rec else 100)
    mark("s4_b")
    marks["judge_cards"] = page.inner_text("#judgeCards")

    # 場面5：冷蔵庫に対策の写真 → Gemini の判定（保存済み）→ 盾のマーク
    page.click("#backTo3")
    wait(400)
    mark("s5_a")
    page.mouse.click(*ts.to_client(page, *ts.FRIDGE_XY))
    page.wait_for_selector("#measureBox:not([hidden])")
    scroll("document.querySelector('#measureBox').offsetTop - 80")
    wait(600)
    if ph["fridge_before"]:  # 対策前の判定を見せてから、写真を差し替える
        mark("s5_before")
        rects["measure_before"] = union(rect_of(page, "#photoList"), rect_of(page, "#measureResult"))
        wait(2000 if rec else 100)
        while page.locator("#photoList .x").count():  # 対策前の写真を全部外す
            page.locator("#photoList .x").first.click()
            wait(150)
        wait(400)
        mark("s5_swap")
    attach_photo(page, "#photoInput", ph["fridge_after"], "#photoList .ph img")
    wait(700)
    page.click("#analyzeBtn")
    page.wait_for_selector("#measureResult .m-head", timeout=400_000)
    scroll("document.querySelector('#measureBox').offsetTop - 80")
    wait(400)
    mark("s5_result")
    rects["measure"] = union(rect_of(page, "#photoList"), rect_of(page, "#measureResult"))
    wait(1500 if rec else 100)
    marks["measure_src"] = page.inner_text("#measureResult .m-src")
    marks["measure_text"] = page.inner_text("#measureResult")
    page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
    wait(500)
    mark("s5_shield")
    fx, fy = ts.to_client(page, *ts.FRIDGE_XY)
    rects["shield"] = [fx - 170, fy - 150, fx + 170, fy + 150]
    wait(1500 if rec else 100)
    mark("s5_b")

    # 場面6：再判定 → 対策の前と後（左右同時再生）→ 比較表
    mark("s6_a")
    page.click("#judgeBtn")
    wait(6500)
    mark("s6_judged")
    page.click("#compareBtn")
    page.wait_for_selector("#compareStage:not([hidden])")
    mark("s6_cmp")
    cor = (*ts.S1K(-1.9, -0.4), *ts.S1K(2.5, 4.7))  # 冷蔵庫と玄関への通路のまわり（左右で同じ範囲。経路のラベルまで入れる）
    rects["cmp_a"], rects["cmp_b"] = svg_rect(page, "cmpA", *cor), svg_rect(page, "cmpB", *cor)
    rects["cmp_plans"] = union(rect_of(page, "#cmpA"), rect_of(page, "#cmpB"))
    wait(6800 if rec else 300)
    mark("s6_table")
    rects["cmp_table"] = union(rect_of(page, "#cmpSummary"), rect_of(page, ".cmp-table"))
    wait(1500 if rec else 100)
    mark("s6_b")
    marks["compare"] = page.inner_text("#cmpSummary") + "\n" + page.inner_text(".cmp-table")

    # 場面7：助言（賃貸）。スクロールせず、一つ目の対策の段落に寄る
    page.click("#cmpClose")
    wait(400)
    page.click("#toAdvice")
    page.wait_for_selector("#adviceBody > *", timeout=600_000)
    wait(300)
    mark("s7_a")
    marks["advice_src"] = page.inner_text("#adviceMeta")
    marks["advice_fallback"] = page.is_visible("#adviceNotice") and "保存済みの助言がない" in page.inner_text("#adviceNotice")
    if not rec:
        return
    rects["advice_all"] = rect_of(page, "#adviceBody")
    para = advice_para(page)
    if not para:
        page.screenshot(path=WORK / "advice_debug.png")
        raise SystemExit("助言の一つ目の対策（「1.」で始まる見出し）が見つかりません：" + marks["advice_src"])
    rects["advice_para"], marks["advice_head"] = para[:4], para[4]
    if para[3] > H - 10:
        raise SystemExit(f"助言の一つ目の対策が画面の下にはみ出しています（下端 {para[3]:.0f}px）")
    wait(4000)
    mark("s7_b")


def record(ph):
    from playwright.sync_api import sync_playwright

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    ts.wait_server()
    ts.reset_sample()
    marks, rects = {}, {}
    with sync_playwright() as p:
        # 表示倍率はブラウザの起動時にも指定する（context の device_scale_factor だけだと、録画が 1920×1080 のまま
        # 3840×2160 の左上に置かれることがある）
        browser = p.chromium.launch(channel="chrome", args=[f"--force-device-scale-factor={SCALE}"])
        finals = direct_positions(browser, placements(ph))
        ctx = new_context(browser, accept_downloads=True, record_video_dir=str(WORK),
                          record_video_size={"width": W * SCALE, "height": H * SCALE})
        ctx.add_init_script(FAKE_CURSOR)
        page = ctx.new_page()
        t0 = time.time()
        mark = lambda name: marks.__setitem__(name, round(time.time() - t0, 2))  # noqa: E731
        wait = page.wait_for_timeout
        scroll = lambda js: page.evaluate(f"document.querySelector('.panel').scrollTop = {js}")  # noqa: E731
        page.goto(f"{ts.BASE_URL}/?demo=1")
        wait(800)
        # 時刻合わせ：画面全体を一瞬黒くする（録画の開始は t0 より少し遅れるので、編集で黒い区間を探してずれを測る）
        page.evaluate("""() => { const d = document.createElement('div'); d.id = 'syncBlack';
            d.style.cssText = 'position:fixed;inset:0;background:#000;z-index:99999'; document.body.appendChild(d); }""")
        wait(100)
        mark("sync")
        wait(700)
        page.evaluate("document.getElementById('syncBlack').remove()")
        wait(900)
        run_flow(page, ph, finals, wait, scroll, mark, rects, marks)

        # 場面8：防災マップ（PDF の確認用画像）→ 定期点検
        maps = ROOT / "webdata" / "maps"
        before = set(maps.glob("*_p1.png"))
        with page.expect_download(timeout=120_000) as dl:
            page.click("#mapBtn2")
        dl.value.save_as(WORK / "map.pdf")
        wait(500)
        new = sorted(set(maps.glob("*_p1.png")) - before)
        shutil.copy(new[-1], WORK / "map_p1.png")
        page.click('#stepper li[data-step="6"]')
        wait(600)
        mark("s8_insp_a")
        wait(2500)
        mark("s8_insp_b")
        video = page.video.path()
        ctx.close()
        browser.close()
    shutil.move(video, WORK / "rec.webm")
    marks["photos"] = {k: ("・".join(Path(p).name for p in v) if isinstance(v, list) else v) for k, v in ph.items()}
    (WORK / "marks.json").write_text(json.dumps({"scale": SCALE, "marks": marks, "rects": rects}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    ts.reset_sample()
    return marks, rects


def prepare_items(ph):
    """--prepare で作るもの：(表示名, 種類, 写真, 家具・置き場所の名前)。写真ごとに1件"""
    items = [("冷蔵庫（対策後）", "measure", ph["fridge_after"], FRIDGE_NAME),
             ("備蓄品（画面で読み取る）", "stock", ph["stock"], "非常食"),
             ("玄関の水", "stock", ph["water"], "水"),
             ("寝室の袋", "stock", ph["bag"], "懐中電灯")]
    if ph["fridge_before"]:
        items.insert(0, ("冷蔵庫（対策前）", "measure", ph["fridge_before"], FRIDGE_NAME))
    seen, out = set(), []
    for it in items:  # 置かないもの（写真なし）は飛ばす。同じ写真を同じ種類で2回送らない（保存の鍵が同じ）
        if not it[2]:
            continue
        k = (it[1], tuple(sorted(photo_id(p) for p in it[2])))
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


def prepare_photo(kind, paths, name):
    """写真（1枚または複数を1件として）を Gemini で判定・読み取りする（成功するとサーバーがすぐ保存する）。(成功か, 説明)"""
    import requests

    hid = "sample-1k"
    ids = []
    for path in paths:
        with open(path, "rb") as f:
            r = requests.post(f"{ts.BASE_URL}/api/houses/{hid}/photos", files={"file": (Path(path).name, f)}, timeout=60)
        r.raise_for_status()
        ids.append(r.json()["id"])
    body = {"house_id": hid, "photo_ids": ids, ("name" if kind == "measure" else "spot"): name}
    try:
        r = requests.post(f"{ts.BASE_URL}/api/{kind}", json=body, timeout=1500)
    except requests.RequestException as e:
        return False, f"通信の失敗（{type(e).__name__}）"
    if not r.ok:
        return False, f"{r.status_code} {r.json().get('detail', '')}"
    d = r.json()
    return d.get("source") == "gemini", ("保存済み" if d.get("cached") else "今回作成") + f"（Gemini {d.get('model')}）"


def capture_advice_body(ph):
    """録画と同じ操作を ?demo=1 で録画せずに通し（Gemini は呼ばない）、助言の依頼の中身を取り出す。
    録画のときと同じ中身なので、これで作った助言は録画で保存済みとして使われる"""
    from playwright.sync_api import sync_playwright

    ts.reset_sample()
    bodies = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        finals = direct_positions(browser, placements(ph))
        ctx = new_context(browser)
        page = ctx.new_page()
        page.on("request", lambda req: bodies.append(req.post_data) if req.url.endswith("/api/advise") else None)
        page.goto(f"{ts.BASE_URL}/?demo=1")
        marks = {}
        run_flow(page, ph, finals, page.wait_for_timeout,
                 lambda js: page.evaluate(f"document.querySelector('.panel').scrollTop = {js}"), marks=marks)
        ctx.close()
        browser.close()
    ts.reset_sample()
    if not bodies:
        raise SystemExit("助言の依頼が見つかりませんでした")
    return json.loads(bodies[-1]), marks


def prepare(ph):
    """保存済みのない写真の判定・読み取りと助言を、1件ずつ Gemini で作る。成功したものはすぐ保存されるので、
    途中で失敗しても、もう一度 --prepare を付けて実行すれば、保存済みを飛ばして残りだけ送る。
    最後に、済んだもの・残っているものを一覧で表示する。全部済んだら True"""
    import requests

    ts.wait_server()
    rows, done = [], True
    for label, kind, path, name in prepare_items(ph):
        r = saved_result(kind, path)  # path は写真のリスト
        if r:
            ok, msg = True, f"保存済み（Gemini {r.get('model')}）"
        else:
            print(f"  {label}：Gemini に送っています…", flush=True)
            ok, msg = prepare_photo(kind, path, name)
        rows.append(("済み" if ok else "残り", label, "・".join(Path(p).name for p in path), msg))
        done &= ok
    if done:  # 助言は写真の結果（備蓄の日数・冷蔵庫の対策）で中身が変わるので、写真が全部済んでから
        print("  助言：録画と同じ操作で依頼の中身を作っています（Gemini は呼びません）…", flush=True)
        body, _ = capture_advice_body(ph)
        body.update(demo=False, live=False)  # 保存済み（中身が完全に同じもの）があれば Gemini を呼ばない
        print("  助言：Gemini に送っています…", flush=True)
        try:
            d = requests.post(f"{ts.BASE_URL}/api/advise", json=body, timeout=1500).json()
            ok = d.get("source") == "gemini"
            if not ok:
                msg = "Gemini が混み合っていて作れませんでした（定型文）"
            else:
                msg = ("保存済み" if d.get("cached") else "今回作成") + f"（Gemini {d.get('model')}）"
        except requests.RequestException as e:
            ok, msg = False, f"通信の失敗（{type(e).__name__}）"
        rows.append(("済み" if ok else "残り", "助言（賃貸）", "", msg))
        done &= ok
    else:
        rows.append(("残り", "助言（賃貸）", "", "写真が全部済んでから作ります"))
    print("\n--prepare の結果：")
    for st, label, name, msg in rows:
        print(f"  [{st}] {label}" + (f"：{name}" if name else "") + f" → {msg}")
    if not done:
        print("  → 残りがあります。時間をおいて、同じ引数で --prepare を付けてもう一度実行してください（済んだものは送りません）")
    return done


# ---------- 編集の道具 ----------
def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def sync_offset(rec, sync_mark):
    """録画の中で画面が黒い区間の始まり（＝印 sync の 0.1 秒前）を探し、印の時刻 → 録画の時刻のずれを返す"""
    r = subprocess.run([ffmpeg(), "-hide_banner", "-t", "6", "-i", str(rec), "-vf", "blackdetect=d=0.2:pix_th=0.05",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"black_start:([\d.]+)", r.stderr)
    if not m:
        raise SystemExit("録画の中に時刻合わせの黒い画面が見つかりません（録画が画面全体を映していない可能性。表示倍率の指定を確認）")
    return float(m.group(1)) + 0.1 - sync_mark


class Clip:
    """録画の区間 [a, b] を dur 秒で見せる（b を省くと a のコマで止める）。カメラは cam0 → cam1 へなめらかに動く。
    kind="pair"：左右の間取りを同じ範囲で切り抜いて並べる（cam0 = 左の枠、cam1 = 右の枠。dz で少しずつ寄る）"""

    def __init__(self, dur, a, b=None, cam0=FULL, cam1=None, kind="rec", dz=0.0, xfade=0.0, text=None):
        self.dur, self.a, self.b, self.xfade = round(dur, 2), a, (a if b is None else b), xfade
        self.text = text  # このクリップから字幕を切り替える（None なら場面の字幕のまま）
        self.cam0, self.cam1, self.kind, self.dz = cam0, (cam0 if cam1 is None else cam1), kind, dz

    @property
    def moving(self):
        return self.kind != "rec" or self.b - self.a > 0.3 or self.cam0 != self.cam1


class Reader:
    """録画の区間を 30fps のコマとして順に読む（録画の解像度のまま）"""

    def __init__(self, rec, a, b, scale):
        self.w, self.h = W * scale, H * scale
        self.n_max = max(1, int(round((b - a) * FPS)) + 1)
        self.p = subprocess.Popen([ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, a):.3f}", "-i", str(rec),
                                   "-t", f"{(b - a) + 0.4:.3f}", "-vf", f"fps={FPS}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                  stdout=subprocess.PIPE)
        self.frames, self.last = 0, None

    def get(self, i):
        i = min(i, self.n_max - 1)
        size = self.w * self.h * 3
        while self.frames <= i:
            buf = self.p.stdout.read(size)
            if len(buf) < size:
                break
            self.last = Image.frombytes("RGB", (self.w, self.h), buf)
            self.frames += 1
        if self.last is None:
            raise SystemExit("録画のコマを読めません")
        return self.last

    def close(self):
        self.p.stdout.close()
        self.p.kill()


def smooth(u):
    return u * u * (3 - 2 * u)


def lerp_box(b0, b1, u):
    return tuple(a + (b - a) * u for a, b in zip(b0, b1))


def focus(rect, pad=36, min_h=260):
    """rect が入る 16:9 の枠（画面の外にはみ出さないように寄せる）"""
    x0, y0, x1, y1 = rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad
    w, h = x1 - x0, max(y1 - y0, min_h)
    if w / h < W / H:
        w = h * W / H
    else:
        h = w * H / W
    w, h = min(w, W), min(h, H)
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    x0 = min(max(cx - w / 2, 0), W - w)
    y0 = min(max(cy - h / 2, 0), H - h)
    return (x0, y0, x0 + w, y0 + h)


def exact(rect, pad=0, pady=None):
    """rect そのもの（縦横の比は変えない。余りは帯の色）。pady を指定すると上下の余白だけ変える（隣の行を入れない）"""
    py = pad if pady is None else pady
    return (rect[0] - pad, rect[1] - py, rect[2] + pad, rect[3] + py)


def view(frame, box, scale, aw=CW, ah=CH):
    """枠 box（画面の座標）を録画の解像度のまま切り抜き、aw×ah に収まるように拡大・縮小する"""
    x0, y0, x1, y1 = box
    w, h = min(x1 - x0, W), min(y1 - y0, H)  # 録画の画面の内側に収める（大きさは変えずに寄せる）
    x0, y0 = min(max(x0, 0), W - w), min(max(y0, 0), H - h)
    s = min(aw / w, ah / h)
    return frame.resize((int(round(w * s)), int(round(h * s))), Image.BICUBIC,
                        box=(x0 * scale, y0 * scale, (x0 + w) * scale, (y0 + h) * scale))


# ---------- 字幕・静止画 ----------
def cap_font(size):
    """字幕のフォント。BIZ UDPゴシック（英字の幅が字ごとに変わる版。等幅だと「Gemini」の字間が空く）があれば使う"""
    p = Path(r"C:\Windows\Fonts\BIZ-UDGothicB.ttc")
    return ImageFont.truetype(str(p), size, index=1) if p.exists() else jp_font(size, bold=True)


def base_canvas(text, label=None):
    """字幕の帯に字幕を書いた背景と、アプリの画面を置く領域の高さ。
    label（補足）があれば、帯を少し高くして、字幕の上に小さな行で書く（画面に重ねない）"""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    band = BAND_LABEL if label else H - CH
    top = H - band
    lines = text.split("\n")
    size = 44 if len(lines) > 1 else 50
    f = cap_font(size)
    lh = size + 10
    block = lh * len(lines) + (34 if label else 0)
    y = top + (band - block) / 2 + 2
    if label:
        fl = cap_font(26)
        d.text(((W - d.textlength(label, font=fl)) / 2, y), label, font=fl, fill=(150, 185, 255))
        y += 34
    for line in lines:
        d.text(((W - d.textlength(line, font=f)) / 2, y), line, font=f, fill="white", stroke_width=3, stroke_fill="black")
        y += lh
    return im, top


def text_png(text, size, pad, box=None, stroke=0, color="white"):
    f = cap_font(size)
    tw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(text, font=f))
    im = Image.new("RGBA", (tw + pad * 2, size + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if box:
        d.rounded_rectangle((0, 0, im.width - 1, im.height - 1), im.height // 2, fill=box)
    d.text((pad, pad - size // 8), text, font=f, fill=color, stroke_width=stroke, stroke_fill="black")
    return im


def still_map(ah):
    m = Image.open(WORK / "map_p1.png").convert("RGB")
    mh = ah - 40
    return m.resize((m.width * mh // m.height, mh), Image.LANCZOS)


def title_card():
    im = Image.new("RGB", (W, H), (22, 52, 120))
    d = ImageDraw.Draw(im)
    for txt, size, y, col in (("おうち防災チェック", 120, 380, "white"),
                              ("間取り図と Gemini で、深夜の大地震に備える", 46, 560, (210, 225, 255))):
        f = cap_font(size)
        d.text(((W - d.textlength(txt, font=f)) / 2, y), txt, font=f, fill=col)
    return im


def night_box(plan_rect, u):
    """場面1：間取りだけを切り抜き、ゆっくり寄る（パレットは映さない）"""
    x0, y0, x1, y1 = plan_rect
    z = 1 + 0.07 * smooth(u)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + 30 * smooth(u)
    w, h = (x1 - x0) / z, (y1 - y0) / z
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def shrink(box, z):
    """枠の中心を変えずに 1/z に縮める（z > 1 で寄る）"""
    cx, cy, w, h = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, (box[2] - box[0]) / z, (box[3] - box[1]) / z
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


# ---------- 台本（場面ごとの録画の区間とカメラ）----------
def scenes(m, r):
    before = "s5_before" in m  # 対策前の写真があるとき：場面5を1秒長くし、場面6を1秒縮める（合計は同じ 89 秒）
    plan = focus(r["plan"], pad=30)
    k = focus(r["k_area"], pad=20)
    cor = focus(r["corridor"], pad=20)
    cut = m.get("stock_note_cut")
    stock = exact(r["stock_table"], 30, 0) if cut else focus(r["stock_table"], pad=24)
    meas = focus(r["measure"], pad=24)
    shield = focus(r["shield"], pad=0)
    card = focus(r["card_entr"], pad=30)
    sc = focus(r["stockcard"], pad=40)
    cmp_t = focus(r["cmp_table"], pad=24)
    para = exact(r["advice_para"])
    tight = lambda rect, pad: focus(rect, pad=pad)  # noqa: E731
    move = {key: focus(r[f"move_{key}"], pad=110, min_h=330) for key in ("bed", "fridge")}

    # 場面2：枠が浮かぶところはほぼ録画と同じ速さ。最後の部分で秒数を合わせる
    d2 = 10.5
    reveal = min(3.6, round(m["s2_revealed"] - m["s2_boxes"] + 0.3, 1))  # 長いときは少しだけ速める
    s2_last = round(d2 - (0.8 + reveal + 1.6 + 2.4), 2)
    if s2_last < 1.4:
        raise SystemExit(f"場面2が長すぎます（最後の部分が {s2_last:.1f} 秒）")

    # 場面3：ベッドと冷蔵庫は寄って、運ぶところをゆっくり見せる（録画は 4K で操作が遅いので、少し縮める）。
    # 冷蔵庫は回転ボタンまでポインターを運んで押す。残りの5件は映さず、「全部置き終わった状態」へゆっくり切り替える
    d3 = 12.0
    span = lambda a, b, cap: min(cap, round(m[b] - m[a], 1))  # noqa: E731
    bed_d, fr_d = span("s3_bed_drag_a", "s3_bed_b", 1.6), span("s3_fridge_drag_a", "s3_fridge_drag_b", 1.5)
    rot = focus(r["rot_fridge"], pad=30)  # 冷蔵庫と回転ボタンが両方入る枠
    click = m["s3_fridge_click"]
    s3_last = round(d3 - (0.7 + bed_d + 0.6 + fr_d + 1.0 + 0.9 + 0.7 + 1.2 + 0.9 + 0.9), 2)
    if s3_last < 2.0:
        raise SystemExit(f"場面3が長すぎます（備蓄の表の部分が {s3_last:.1f} 秒）")
    s3 = [Clip(0.7, m["s3_bed_a"], m["s3_bed_drag_a"], plan, move["bed"]),           # ベッドを置いて寄る
          Clip(bed_d, m["s3_bed_drag_a"], m["s3_bed_b"], move["bed"]),               # ゆっくり運ぶ
          Clip(0.6, m["s3_fridge_a"], m["s3_fridge_drag_a"], move["bed"], move["fridge"]),
          Clip(fr_d, m["s3_fridge_drag_a"], m["s3_fridge_drag_b"], move["fridge"]),  # 冷蔵庫を運ぶ
          Clip(1.0, m["s3_fridge_drag_b"], click - 0.25, move["fridge"], rot),       # 回転ボタンへポインターを運ぶ
          Clip(0.9, click - 0.25, click + 0.55, rot),                                 # 押す → 0.3 秒で回る
          Clip(0.7, click + 0.55, m["s3_fridge_b"], rot, move["fridge"]),            # 回った冷蔵庫に戻る
          Clip(1.2, m["s3_placed"], m["s3_placed"] + 0.6, plan, shrink(plan, 1.03), xfade=0.9),  # 全部置き終わった状態へ
          Clip(0.9, m["s3_stock"], m["s3_read"]),
          Clip(0.9, m["s3_read"], m["s3_read"] + 1.0, FULL, stock),
          Clip(s3_last, m["s3_read"] + 1.0, m["s3_b"] - 0.4, stock,  # 終わりは少し手前まで（次の操作が始まる前）
               exact(r["stock_table"], 12, 0) if cut else tight(r["stock_table"], 10))]

    b = before  # 対策前の写真があるときは、各部分を少しずつ短くして場面5を 13 秒にする（なければ 12 秒）
    s5 = ([Clip(1.0, m["s5_a"], m["s5_before"]),
           Clip(0.5, m["s5_before"], m["s5_before"] + 0.3, FULL, focus(r["measure_before"], pad=24)),
           Clip(1.6, m["s5_before"] + 0.3, m["s5_before"] + 1.8, focus(r["measure_before"], pad=24),
                tight(r["measure_before"], 12)),
           Clip(0.6, m["s5_before"] + 1.8, m["s5_swap"], tight(r["measure_before"], 12), FULL),
           Clip(2.0, m["s5_swap"], m["s5_result"])] if b else
          [Clip(2.8, m["s5_a"], m["s5_result"])]) + [
        Clip(0.9 if b else 1.0, m["s5_result"], m["s5_result"] + 0.5, FULL, meas),
        Clip(3.0 if b else 4.0, m["s5_result"] + 0.5, m["s5_result"] + 1.4, meas, tight(r["measure"], 12)),
        Clip(1.0 if b else 1.2, m["s5_shield"], m["s5_shield"] + 0.4, plan, shield),
        Clip(2.4 if b else 3.0, m["s5_shield"] + 0.4, m["s5_b"], shield, tight(r["shield"], -40))]

    return [
        {"no": 1, "title": "課題", "special": "night",
         "text": "真っ暗な部屋から、あなたは玄関まで逃げられますか？",
         "clips": [Clip(6, m["s1_a"], kind="night")]},
        {"no": 2, "title": "Gemini が間取り図を読む",
         "label": "青い枠が、Gemini の読み取った部屋（橙はドア）",
         "text": "間取り図を渡すと、Gemini が部屋やドア、\nどこがつながっているかまで読み取ります。",
         "clips": [Clip(0.8, m["s2_a"], m["s2_boxes"], FULL, plan),
                   Clip(reveal, m["s2_boxes"], m["s2_revealed"] + 0.3, plan, shrink(plan, 1.03)),  # 枠が1つずつ浮かぶ
                   Clip(1.6, m["s2_revealed"] + 0.3, m["s2_drag_a"], shrink(plan, 1.03), k,  # K を選び、東の壁のつまみへ寄る
                        text="読み取りがずれた所は、ドラッグで手直しできます。"),
                   Clip(2.4, m["s2_drag_a"], m["s2_drag_b"], k),                            # ゆっくりドラッグ
                   Clip(s2_last, m["s2_drag_b"], m["s2_b"], k, plan)]},                    # 玄関の右の辺も直して、引く
        {"no": 3, "title": "家具と備蓄を置く",
         "text": "家具や備蓄を置き、備蓄品は写真から\nGemini が品名と数を読み取ります。",
         "clips": s3},
        {"no": 4, "title": "地震の判定（対策前）",
         "text": "冷蔵庫が倒れると、玄関への唯一の通路がふさがり、\n玄関の水にも届きません。",
         "clips": [Clip(1.2, m["s4_a"], m["s4_click"], xfade=0.5),  # 場面3の終わりから短いクロスフェード
                   Clip(1.3, m["s4_click"], m["s4_click"] + 1.3, FULL, cor),
                   Clip(4.8, m["s4_click"] + 1.3, m["s4_anim_b"], cor, tight(r["corridor"], 0)),
                   Clip(0.9, m["s4_anim_b"], m["s4_cards"], tight(r["corridor"], 0), FULL),
                   Clip(1.6, m["s4_cards"], m["s4_cards"] + 0.4, FULL, card),
                   Clip(2.0, m["s4_cards"] + 0.4, m["s4_cards"] + 2.4, card, shrink(card, 1.04)),  # 「行けない」で 2 秒
                   Clip(1.0, m["s4_cards"] + 2.4, m["s4_cards"] + 2.8, shrink(card, 1.04), sc),
                   Clip(3.2, m["s4_cards"] + 2.8, m["s4_b"], sc, tight(r["stockcard"], 26))]},  # 要の数字
        {"no": 5, "title": "写真で対策を確認",
         "text": "対策した写真を撮ると、Gemini が\n固定具の種類と取り付けを確かめます。",
         "clips": s5},
        {"no": 6, "title": "対策の前と後",
         "text": "もう一度揺らすと、冷蔵庫は倒れず、\n玄関まで逃げられるようになりました。",
         "clips": [Clip(2.8 if before else 3.8, m["s6_a"], m["s6_judged"], FULL, plan),
                   Clip(6.8, m["s6_cmp"], m["s6_table"], exact(r["cmp_a"], 24), exact(r["cmp_b"], 24), kind="pair", dz=0.06),
                   Clip(1.2, m["s6_table"], m["s6_table"] + 0.5, focus(r["cmp_plans"], pad=10), cmp_t),
                   Clip(3.2, m["s6_table"] + 0.5, m["s6_b"], cmp_t, tight(r["cmp_table"], 14))]},
        {"no": 7, "title": "Gemini の助言",
         "text": "冷蔵庫の固定を確かめたうえで、まず枕元の明かりや靴など、\n次にやるべきことを Gemini が優先順に提案します。",
         "clips": [Clip(1.6, m["s7_a"], m["s7_a"] + 1.0, FULL, focus(r["advice_all"], pad=10)),
                   Clip(1.4, m["s7_a"] + 1.0, m["s7_a"] + 1.8, focus(r["advice_all"], pad=10), exact(para, 30, 0)),
                   Clip(7.0, m["s7_a"] + 1.8, m["s7_b"], exact(para, 30, 0), para)]},
        {"no": 8, "title": "締め",
         "text": "印刷して貼れる防災マップと、定期点検で、\nわが家の防災を続けられます。",
         "clips": [Clip(2.5, 0, kind="map"), Clip(2.5, m["s8_insp_a"], m["s8_insp_b"]), Clip(3.0, 0, kind="title")]},
    ]


def pair_view(frame, c, u, scale, ah):
    """左右の間取りを同じ範囲で切り抜いて並べ、上に「対策前」「対策後」を書く"""
    gap = 24
    aw = (CW - gap) // 2
    z = 1 + c.dz * smooth(u)
    a, b = view(frame, shrink(c.cam0, z), scale, aw, ah - 70), view(frame, shrink(c.cam1, z), scale, aw, ah - 70)
    out = Image.new("RGB", (CW, ah), BG)
    for k, (im, label, col) in enumerate(((a, "対策前", (200, 50, 50)), (b, "対策後", (30, 140, 80)))):
        x = k * (aw + gap) + (aw - im.width) // 2
        out.paste(im, (x, 70 + (ah - 70 - im.height) // 2))
        t = text_png(label, 38, 12, box=col)
        out.paste(t, (k * (aw + gap) + (aw - t.width) // 2, 8), t)
    return out


# ---------- 編集 ----------
def edit(marks, rects, scale):
    rec = WORK / "rec.webm"
    off = sync_offset(rec, marks["sync"])
    print(f"録画と印のずれ：{off:+.2f} 秒（補正する）")
    m = {k: (v + off if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in marks.items()}
    plan_scenes = scenes(m, rects)
    total = sum(round(c.dur * FPS) for s in plan_scenes for c in s["clips"])
    enc = subprocess.Popen([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                            "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT_MP4)],
                           stdin=subprocess.PIPE)
    night_txt = text_png("深夜2時、震度6強。", 118, 24, stroke=6)
    black = Image.new("RGB", (W, H))
    rows, t, n_out, last = [], 0.0, 0, None
    for s in plan_scenes:
        dur = round(sum(c.dur for c in s["clips"]), 2)
        canvas, ah = base_canvas(s["text"], s.get("label"))
        for c in s["clips"]:
            if c.text:  # 場面の途中で字幕を切り替える（補足の行と帯の高さはそのまま）
                canvas, ah = base_canvas(c.text, s.get("label"))
            nf = int(round(c.dur * FPS))
            nx = int(round(c.xfade * FPS))  # 直前のコマから、このクリップへクロスフェードするコマ数
            reader = Reader(rec, c.a, c.b, scale) if c.kind in ("rec", "night", "pair") else None
            fixed = still_map(ah) if c.kind == "map" else title_card() if c.kind == "title" else None
            for i in range(nf):
                u = i / max(1, nf - 1)
                if c.kind == "title":
                    out = fixed
                else:
                    if c.kind == "map":
                        content = fixed
                    else:
                        frame = reader.get(int(round(u * (c.b - c.a) * FPS)))
                        if c.kind == "pair":
                            content = pair_view(frame, c, u, scale, ah)
                        else:
                            box = night_box(rects["plan_only"], u) if c.kind == "night" else lerp_box(c.cam0, c.cam1, smooth(u))
                            content = view(frame, box, scale, CW, ah)
                        if c.kind == "night":
                            content = ImageEnhance.Brightness(content).enhance(0.3)
                    out = canvas.copy()
                    out.paste(content, ((CW - content.width) // 2, (ah - content.height) // 2))
                    if c.kind == "night":  # 「深夜2時、震度6強。」を大きく（0.4 秒後から浮かび上がる）
                        a = min(1.0, max(0.0, (i / FPS - 0.4) / 0.6))
                        if a > 0:
                            txt = night_txt.copy()
                            txt.putalpha(txt.getchannel("A").point(lambda v: int(v * a)))
                            out.paste(txt, ((W - txt.width) // 2, (ah - txt.height) // 2 - 10), txt)
                if i < nx and last is not None:  # 画面の部分だけ重ねる（字幕は重ねると読めないので切り替える）
                    mixed = Image.blend(last, out, smooth((i + 1) / (nx + 1)))
                    mixed.paste(out.crop((0, ah, W, H)), (0, ah))
                    out = mixed
                if n_out < 15:  # 最初のフェードイン・最後のフェードアウト
                    out = Image.blend(black, out, n_out / 15)
                elif n_out >= total - 18:
                    out = Image.blend(black, out, max(0.0, (total - 1 - n_out) / 18))
                enc.stdin.write(out.tobytes())
                n_out += 1
                if i == nf - 1:
                    last = out
            if reader:
                reader.close()
        moving = sum(c.dur for c in s["clips"] if c.moving)
        rows.append(f"{s['no']}. {t:5.1f}〜{t + dur:5.1f} 秒（{dur:g} 秒）{s['title']}"
                    f"（動き・ズームのある時間 {moving:.1f} 秒・止まったまま {dur - moving:.1f} 秒）")
        t += dur
        print(rows[-1], flush=True)
    enc.stdin.close()
    enc.wait()
    rows.append(f"合計 {t:.1f} 秒（1920×1080・30fps・音声なし。上 1920×960 に画面、下 120px に字幕の帯。録画は表示倍率 {scale}）")
    rows += ["", "使った写真と結果："] + [f"  {k}：{v}" for k, v in (marks.get("photos") or {}).items()]
    rows += [f"  冷蔵庫の判定：{marks.get('measure_src', '')}", f"  備蓄品の読み取り：{marks.get('stock_src', '').splitlines()[0] if marks.get('stock_src') else ''}",
             f"  助言：{marks.get('advice_src', '')}"]
    OUT_LIST.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(rows[len(plan_scenes)])


def warn_results(marks):
    """録画のあとで、画面に出た結果が保存済みの Gemini の結果だったかを確かめる"""
    probs = []
    if "Gemini" not in marks.get("measure_src", ""):
        probs.append("冷蔵庫の判定が Gemini の保存済みの結果ではありません：" + marks.get("measure_src", ""))
    if "Gemini" not in marks.get("stock_src", ""):
        probs.append("備蓄品の読み取りが Gemini の保存済みの結果ではありません")
    if marks.get("advice_fallback") or "Gemini" not in marks.get("advice_src", ""):
        probs.append("助言が保存済みの Gemini の結果ではありません（定型文）。--prepare を付けて実行すると作れます")
    for p in probs:
        print("※ " + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description="応募動画（?demo=1 の録画と編集）")
    ap.add_argument("--edit", action="store_true", help="録画せず、前回の録画から編集だけやり直す")
    ap.add_argument("--fridge-after", nargs="+", default=[str(PHOTOS / "fridge_belt.png")],
                    help="冷蔵庫の対策後の写真（複数枚は1件として判定）")
    ap.add_argument("--fridge-before", nargs="+", default=None, help="冷蔵庫の対策前の写真（省略可）")
    ap.add_argument("--stock", nargs="+", default=[str(PHOTOS / "stock_food.png")],
                    help="玄関の非常食の置き場所の写真（画面で読み取る。複数枚は1件として読み取る）")
    ap.add_argument("--water", nargs="+", default=[str(PHOTOS / "stock_water.png")],
                    help="玄関の水の写真（画面に映さない）。none で水の置き場所を置かない（水が --stock の写真に写っているとき）")
    ap.add_argument("--bag", nargs="+", default=[str(PHOTOS / "stock_water.png")],
                    help="寝室の袋の写真（画面に映さない）。none で読み取らない（懐中電灯の置き場所は置く）")
    ap.add_argument("--alarm", action="store_true", help="洋室に火災警報器を置く（写真なし＝製造年は不明）")
    ap.add_argument("--no-light", action="store_true", help="洋室に懐中電灯を置かない（--bag none と一緒に使う）")
    ap.add_argument("--prepare", action="store_true", help="録画の前に、保存済みのない写真と助言を Gemini で作って保存する")
    ap.add_argument("--out", default=None, help="出力する mp4 の名前（省略時は draft_video_v4.mp4。場面の一覧は <名前>_scenes.txt）")
    args = ap.parse_args()
    if args.out:
        global OUT_MP4, OUT_LIST
        OUT_MP4 = ROOT / args.out
        OUT_LIST = ROOT / (Path(args.out).stem + "_scenes.txt")
    if args.edit:
        d = json.loads((WORK / "marks.json").read_text(encoding="utf-8"))
        edit(d["marks"], d["rects"], d.get("scale", 1))
        print(f"保存: {OUT_MP4.name}, {OUT_LIST.name}")
        return
    none = lambda v: None if v in (None, ["none"]) else v  # noqa: E731
    ph = {"fridge_after": args.fridge_after, "fridge_before": args.fridge_before, "stock": args.stock,
          "water": none(args.water), "bag": none(args.bag), "alarm": args.alarm, "no_light": args.no_light}
    if ph["no_light"] and ph["bag"]:
        raise SystemExit("--no-light のときは --bag none にしてください（袋の写真は懐中電灯の置き場所で読み取るため）")
    print("写真：")
    if args.prepare:
        check_photos(ph, need_saved=False)
        print("保存済みのない写真・助言だけ、1件ずつ Gemini に送ります…")
        if not prepare(ph):
            raise SystemExit(1)  # 残りがあるうちは録画しない
    check_photos(ph)
    marks, rects = record(ph)
    warn_results(marks)
    edit(marks, rects, SCALE)
    print(f"保存: {OUT_MP4.name}, {OUT_LIST.name}")


if __name__ == "__main__":
    main()
