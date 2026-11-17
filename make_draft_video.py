"""
応募動画の試作版（90秒以内）を作る。?demo=1 を Playwright で自動操作して録画し、場面ごとに切り出して編集する

  python make_draft_video.py            → 録画 → 編集（draft_video_v2.mp4 と draft_video_v2_scenes.txt）
  python make_draft_video.py --edit     → 録画はせず、前回の録画（screenshots/draft/）から編集だけやり直す

・サーバー（python app.py）を起動しておく。?demo=1 なので Gemini は呼ばない（保存済みの結果と仮の画像を使う）
・画面の構成：上 1920×960 にアプリの画面（要所はズーム）、下 120px は字幕の帯（字幕が画面に重ならない）
・編集：録画（webm）を ffmpeg でコマに分け、Pillow で切り抜き・拡大・字幕を合成して、ffmpeg（imageio-ffmpeg）で mp4 にする
・出力はすべて git に入れない（.gitignore）
"""

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

import take_screenshots as ts
from mapgen import font as jp_font

ROOT = Path(__file__).parent
WORK = ROOT / "screenshots" / "draft"
OUT_MP4 = ROOT / "draft_video_v2.mp4"
OUT_LIST = ROOT / "draft_video_v2_scenes.txt"
W, H, FPS = 1920, 1080, 30
CW, CH = 1920, 960          # アプリの画面を置く領域（下の 120px は字幕の帯）
BG = (24, 27, 35)           # 帯・余白の色
FULL = (0, 0, W, H)
PHOTOS = ROOT / "test_photos"


# ---------- 録画 ----------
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


def direct_positions(browser):
    """take_screenshots.py と同じ置き方（目的地に直接落とす）で置いたときの位置を、録画しない画面で測る。
    保存済みの助言は、この位置での判定結果から作ったものなので、録画でも同じ位置に置く"""
    page = browser.new_page(viewport={"width": W, "height": H})
    page.goto(f"{ts.BASE_URL}/?demo=1")
    ts.load_and_fix(page, shots=False)
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    stage = page.locator("#stage").bounding_box()
    pos = []
    for key, (ix, iy), action in ts.PLACEMENTS:
        cx, cy = ts.to_client(page, ix, iy)
        page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage", target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
        if action:
            page.click(f"#{action}")
        page.wait_for_timeout(150)
        pos.append(page.evaluate(LAST_OBJ))
    page.close()
    ts.reset_sample()
    return pos


def place_slowly(page, key, img_xy, action, final, wait):
    """パレットから間取りの右端（壁の外の空いた所）に置き、ポインターでゆっくり final（画像の座標）まで運ぶ。
    （パレットからのドラッグは HTML5 のドラッグ＆ドロップで、録画には動きが映らないため。
     家具を動かす操作はポインターの移動量だけ動くので、落とした直後の位置から final までの差だけ動かす）"""
    stage = page.locator("#stage").bounding_box()
    sx, sy = ts.to_client(page, 470, img_xy[1])
    page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage",
                       target_position={"x": sx - stage["x"], "y": sy - stage["y"]})
    wait(250)
    o = page.evaluate(LAST_OBJ)
    a, b = ts.to_client(page, *o), ts.to_client(page, *final)
    tx, ty = sx + (b[0] - a[0]), sy + (b[1] - a[1])
    ease_move(page, sx, sy, tx, ty, 26, wait, 22)
    if action:
        wait(150)
        page.click(f"#{action}")
    wait(250)


def record():
    from playwright.sync_api import sync_playwright

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    ts.wait_server()
    ts.reset_sample()
    marks, rects = {}, {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        finals = direct_positions(browser)
        ctx = browser.new_context(viewport={"width": W, "height": H}, accept_downloads=True,
                                  record_video_dir=str(WORK), record_video_size={"width": W, "height": H})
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

        # 場面2：読み込み → 枠 → K を選ぶ（つまみが東の壁）→ ゆっくりドラッグ → 玄関の右の辺
        mark("s2_a")
        wait(500)
        page.click("#sampleBtn")
        page.wait_for_selector("g.box", state="attached")
        mark("s2_boxes")
        wait(1500)
        rects["plan"] = img_rect(page, 0, 0, 492, 1176)
        page.locator("#itemList li").filter(
            has=page.locator("xpath=self::li[normalize-space(text())='K']")).first.click()
        mark("s2_ksel")
        h = page.locator("rect.handle").nth(ts.HANDLES.index("e")).bounding_box()
        sx, sy = h["x"] + h["width"] / 2, h["y"] + h["height"] / 2
        tx, _ = ts.to_client(page, ts.S1K(1.6, 0)[0], 0)
        rects["k_area"] = img_rect(page, *ts.S1K(-0.2, 0.8), *ts.S1K(3.4, 4.6))  # K の枠全体と東の壁のつまみ
        wait(1800)
        mark("s2_drag_a")
        ease_move(page, sx, sy, tx, sy, 60, wait, 25)
        mark("s2_drag_b")
        wait(700)
        ts.drag_handle(page, "玄関", "e", ts.S1K(3.2, 0)[0])
        wait(800)
        mark("s2_b")

        # 場面3：家具と備蓄を置く（動きを見せる）→ 非常食の写真を読み取る
        page.click("#confirmBtn")
        page.wait_for_selector("#paletteFurniture .pal")
        wait(300)
        mark("s3_a")
        for (key, xy, action), final in zip(ts.PLACEMENTS, finals):
            place_slowly(page, key, xy, action, final, wait)
        mark("s3_placed")
        page.mouse.click(*ts.to_client(page, *ts.FOOD_XY))
        page.wait_for_selector("#stockBox:not([hidden])")
        scroll("document.querySelector('#stockBox').offsetTop - 120")
        wait(300)
        mark("s3_stock")
        page.set_input_files("#stockInput", str(PHOTOS / "stock_food.png"))
        page.wait_for_selector("#stockPhotos .ph img")
        wait(600)
        page.click("#stockReadBtn")
        page.wait_for_selector("#stockItems table", timeout=60_000)
        scroll("document.querySelector('#stockBox').offsetTop - 120")
        wait(400)
        mark("s3_read")
        rects["stock_table"] = union(rect_of(page, "#stockMeta"), rect_of(page, "#stockItems"))
        wait(2500)
        mark("s3_b")
        marks["stock_src"] = page.inner_text("#stockMeta")
        # 水・懐中電灯の袋も読み取っておく（録画には使わない。--verify と同じ配置にして、保存済みの助言と一致させる）
        ts.read_stock(page, ts.WATER_XY, PHOTOS / "stock_water.png", None)
        ts.read_stock(page, ts.LIGHT_XY, PHOTOS / "stock_water.png", None)

        # 場面1の素材：判定前の間取り（家具を置いた状態）
        page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
        scroll("0")
        wait(500)
        mark("s1_a")
        rects["plan_only"] = img_rect(page, 0, 40, 492, 1176)
        wait(1500)

        # 場面4：判定（対策前）→ 冷蔵庫が倒れる所 → カード「玄関へ行けない」→ 地震後に使える備蓄
        page.hover("#judgeBtn")
        mark("s4_a")
        rects["corridor"] = img_rect(page, *ts.S1K(-0.9, -0.3), *ts.S1K(2.6, 4.7))
        wait(700)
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
        wait(1500)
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
        page.set_input_files("#photoInput", str(PHOTOS / "fridge_belt.png"))
        page.wait_for_selector("#photoList .ph img")
        wait(700)
        page.click("#analyzeBtn")
        page.wait_for_selector("#measureResult .m-head", timeout=60_000)
        scroll("document.querySelector('#measureBox').offsetTop - 80")
        wait(400)
        mark("s5_result")
        rects["measure"] = rect_of(page, "#measureResult")
        wait(1500)
        marks["measure_src"] = page.inner_text("#measureResult .m-src")
        marks["measure_text"] = page.inner_text("#measureResult")
        page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
        wait(500)
        mark("s5_shield")
        fx, fy = ts.to_client(page, *ts.FRIDGE_XY)
        rects["shield"] = [fx - 170, fy - 150, fx + 170, fy + 150]
        wait(1500)
        mark("s5_b")

        # 場面6：再判定 → 対策の前と後（左右同時再生）→ 比較表
        mark("s6_a")
        page.click("#judgeBtn")
        wait(6500)
        mark("s6_judged")
        page.click("#compareBtn")
        page.wait_for_selector("#compareStage:not([hidden])")
        mark("s6_cmp")
        rects["cmp_plans"] = union(rect_of(page, "#cmpA"), rect_of(page, "#cmpB"))
        wait(6800)
        mark("s6_table")
        rects["cmp_table"] = union(rect_of(page, "#cmpSummary"), rect_of(page, ".cmp-table"))
        wait(1500)
        mark("s6_b")
        marks["compare"] = page.inner_text("#cmpSummary") + "\n" + page.inner_text(".cmp-table")

        # 場面7：助言（賃貸）。スクロールせず、一つ目の対策の段落に寄る
        page.click("#cmpClose")
        wait(400)
        page.click("#toAdvice")
        page.wait_for_selector("#adviceBody > *", timeout=60_000)
        wait(300)
        mark("s7_a")
        rects["advice_all"] = rect_of(page, "#adviceBody")
        para = page.evaluate("""() => {
            const els = [...document.querySelectorAll('#adviceBody *')];
            const head = els.find(e => /^\\s*1[\\.．]/.test(e.textContent) && e.getBoundingClientRect().height < 60);
            if (!head) return null;
            const next = head.nextElementSibling || head;
            const a = head.getBoundingClientRect(), b = next.getBoundingClientRect();
            return [Math.min(a.left, b.left), a.top, Math.max(a.right, b.right), b.bottom, head.textContent.slice(0, 60)]; }""")
        if not para:
            page.screenshot(path=WORK / "advice_debug.png")
            info = page.evaluate("() => [...document.querySelectorAll('#adviceBody *')].slice(0, 30)"
                                 ".map(e => e.tagName + ':' + e.textContent.trim().slice(0, 30))")
            raise SystemExit("助言の一つ目の対策（「1.」で始まる見出し）が見つかりません："
                             + page.inner_text("#adviceMeta") + "\n" + "\n".join(info))
        rects["advice_para"], marks["advice_head"] = para[:4], para[4]
        wait(4000)
        mark("s7_b")
        marks["advice_src"] = page.inner_text("#adviceMeta")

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
    (WORK / "marks.json").write_text(json.dumps({"marks": marks, "rects": rects}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    ts.reset_sample()
    return marks, rects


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
        raise SystemExit("録画の中に時刻合わせの黒い画面が見つかりません")
    return float(m.group(1)) + 0.1 - sync_mark


class Clip:
    """録画の区間 [a, b] を dur 秒で見せる（b を省くと a のコマで止める）。カメラは cam0 → cam1 へなめらかに動く"""

    def __init__(self, dur, a, b=None, cam0=FULL, cam1=None, kind="rec"):
        self.dur, self.a, self.b = dur, a, (a if b is None else b)
        self.cam0, self.cam1, self.kind = cam0, (cam0 if cam1 is None else cam1), kind

    @property
    def moving(self):
        return self.kind != "rec" or self.b - self.a > 0.3 or self.cam0 != self.cam1


class Reader:
    """録画の区間を 30fps のコマとして順に読む"""

    def __init__(self, rec, a, b):
        self.n_max = max(1, int(round((b - a) * FPS)) + 1)
        self.p = subprocess.Popen([ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, a):.3f}", "-i", str(rec),
                                   "-t", f"{(b - a) + 0.4:.3f}", "-vf", f"fps={FPS}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                  stdout=subprocess.PIPE)
        self.frames, self.last = 0, None

    def get(self, i):
        i = min(i, self.n_max - 1)
        while self.frames <= i:
            buf = self.p.stdout.read(W * H * 3)
            if len(buf) < W * H * 3:
                break
            self.last = Image.frombytes("RGB", (W, H), buf)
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


def view(frame, box):
    """枠 box を切り抜き、字幕の帯の上の領域（1920×960）に収まるように拡大する"""
    x0, y0, x1, y1 = box
    w, h = min(x1 - x0, W), min(y1 - y0, H)  # 録画の画面の内側に収める（大きさは変えずに寄せる）
    x0, y0 = min(max(x0, 0), W - w), min(max(y0, 0), H - h)
    x1, y1 = x0 + w, y0 + h
    box = (x0, y0, x1, y1)
    s = min(CW / (x1 - x0), CH / (y1 - y0))
    return frame.resize((int(round((x1 - x0) * s)), int(round((y1 - y0) * s))), Image.BICUBIC, box=box)


# ---------- 字幕・静止画 ----------
def cap_font(size):
    """字幕のフォント。BIZ UDPゴシック（英字の幅が字ごとに変わる版。等幅だと「Gemini」の字間が空く）があれば使う"""
    p = Path(r"C:\Windows\Fonts\BIZ-UDGothicB.ttc")
    return ImageFont.truetype(str(p), size, index=1) if p.exists() else jp_font(size, bold=True)


def base_canvas(text):
    """字幕の帯（下 120px）に字幕を書いた背景"""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    lines = text.split("\n")
    size = 44 if len(lines) > 1 else 50
    f = cap_font(size)
    lh = size + 10
    y = CH + (H - CH - lh * len(lines)) / 2 + 2
    for line in lines:
        d.text(((W - d.textlength(line, font=f)) / 2, y), line, font=f, fill="white", stroke_width=3, stroke_fill="black")
        y += lh
    return im


def text_png(text, size, pad, box=None, stroke=0):
    f = cap_font(size)
    tw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(text, font=f))
    im = Image.new("RGBA", (tw + pad * 2, size + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if box:
        d.rounded_rectangle((0, 0, im.width - 1, im.height - 1), im.height // 2, fill=box)
    d.text((pad, pad - size // 8), text, font=f, fill="white", stroke_width=stroke, stroke_fill="black")
    return im


def still_map():
    m = Image.open(WORK / "map_p1.png").convert("RGB")
    mh = CH - 40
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


# ---------- 台本（場面ごとの録画の区間とカメラ）----------
def scenes(m, r):
    plan = focus(r["plan"], pad=30)
    k = focus(r["k_area"], pad=20)
    cor = focus(r["corridor"], pad=20)
    stock = focus(r["stock_table"], pad=24)
    meas = focus(r["measure"], pad=24)
    shield = focus(r["shield"], pad=0)
    card = focus(r["card_entr"], pad=30)
    sc = focus(r["stockcard"], pad=40)
    cmp_t = focus(r["cmp_table"], pad=24)
    para = focus(r["advice_para"], pad=24)
    tight = lambda rect, pad: focus(rect, pad=pad)  # noqa: E731
    return [
        {"no": 1, "title": "課題", "dur": 6, "special": "night",
         "text": "真っ暗な部屋から、あなたは玄関まで逃げられますか？",
         "clips": [Clip(6, m["s1_a"], kind="night")]},
        {"no": 2, "title": "Gemini が間取り図を読む", "dur": 10,
         "label": "Gemini が部屋・ドア・つながりを読み取る（実際は約1〜2分）",
         "text": "間取り図を渡すと、Gemini が部屋やドア、\nどこがつながっているかまで読み取ります。",
         "clips": [Clip(1.2, m["s2_a"], m["s2_boxes"]),
                   Clip(1.6, m["s2_boxes"], m["s2_ksel"], FULL, plan),
                   Clip(2.0, m["s2_ksel"], m["s2_drag_a"], plan, k),      # K を選び、東の壁のつまみへ寄る
                   Clip(2.4, m["s2_drag_a"], m["s2_drag_b"], k),           # ゆっくりドラッグ
                   Clip(2.8, m["s2_drag_b"], m["s2_b"], k, plan)]},        # 玄関の右の辺も直して、引く
        {"no": 3, "title": "家具と備蓄を置く", "dur": 10,
         "text": "家具や備蓄を置き、備蓄品は写真から\nGemini が品名と数を読み取ります。",
         "clips": [Clip(5.0, m["s3_a"], m["s3_placed"]),
                   Clip(1.2, m["s3_stock"], m["s3_read"]),
                   Clip(1.2, m["s3_read"], m["s3_read"] + 1.0, FULL, stock),
                   Clip(2.6, m["s3_read"] + 1.0, m["s3_b"], stock, tight(r["stock_table"], 10))]},
        {"no": 4, "title": "地震の判定（対策前）", "dur": 15,
         "text": "冷蔵庫が倒れると、玄関への唯一の通路がふさがり、\n玄関の水にも届きません。",
         "clips": [Clip(1.2, m["s4_a"], m["s4_click"]),
                   Clip(1.3, m["s4_click"], m["s4_click"] + 1.3, FULL, cor),
                   Clip(5.0, m["s4_click"] + 1.3, m["s4_anim_b"], cor, tight(r["corridor"], 0)),
                   Clip(0.9, m["s4_anim_b"], m["s4_cards"], tight(r["corridor"], 0), FULL),
                   Clip(2.4, m["s4_cards"], m["s4_cards"] + 0.4, FULL, card),
                   Clip(1.0, m["s4_cards"] + 0.4, m["s4_cards"] + 0.8, card, sc),
                   Clip(3.2, m["s4_cards"] + 0.8, m["s4_b"], sc, tight(r["stockcard"], 26))]},  # 要の数字
        {"no": 5, "title": "写真で対策を確認", "dur": 12,
         "text": "対策した写真を撮ると、Gemini が\n固定具の種類と取り付けを確かめます。",
         "clips": [Clip(2.8, m["s5_a"], m["s5_result"]),
                   Clip(1.0, m["s5_result"], m["s5_result"] + 0.5, FULL, meas),
                   Clip(4.0, m["s5_result"] + 0.5, m["s5_result"] + 1.4, meas, tight(r["measure"], 12)),
                   Clip(1.2, m["s5_shield"], m["s5_shield"] + 0.4, plan, shield),
                   Clip(3.0, m["s5_shield"] + 0.4, m["s5_b"], shield, tight(r["shield"], -40))]},
        {"no": 6, "title": "対策の前と後", "dur": 15,
         "text": "もう一度揺らすと、冷蔵庫は倒れず、\n玄関まで逃げられるようになりました。",
         "clips": [Clip(3.8, m["s6_a"], m["s6_judged"], FULL, plan),
                   Clip(6.8, m["s6_cmp"], m["s6_table"], focus(r["cmp_plans"], pad=10)),
                   Clip(1.2, m["s6_table"], m["s6_table"] + 0.5, focus(r["cmp_plans"], pad=10), cmp_t),
                   Clip(3.2, m["s6_table"] + 0.5, m["s6_b"], cmp_t, tight(r["cmp_table"], 14))]},
        {"no": 7, "title": "Gemini の助言", "dur": 10,
         "text": "判定とハザード情報をもとに、賃貸でもできる\n次の対策を Gemini が提案します。",
         "clips": [Clip(1.6, m["s7_a"], m["s7_a"] + 1.0, FULL, focus(r["advice_all"], pad=10)),
                   Clip(1.4, m["s7_a"] + 1.0, m["s7_a"] + 1.8, focus(r["advice_all"], pad=10), para),
                   Clip(7.0, m["s7_a"] + 1.8, m["s7_b"], para, tight(r["advice_para"], 12))]},
        {"no": 8, "title": "締め", "dur": 8,
         "text": "印刷して貼れる防災マップと、定期点検で、\nわが家の防災を続けられます。",
         "clips": [Clip(2.5, 0, kind="map"), Clip(2.5, m["s8_insp_a"], m["s8_insp_b"]), Clip(3.0, 0, kind="title")]},
    ]


# ---------- 編集 ----------
def edit(marks, rects):
    rec = WORK / "rec.webm"
    off = sync_offset(rec, marks["sync"])
    print(f"録画と印のずれ：{off:+.2f} 秒（補正する）")
    m = {k: (v + off if isinstance(v, (int, float)) else v) for k, v in marks.items()}
    plan_scenes = scenes(m, rects)
    total = sum(round(c.dur * FPS) for s in plan_scenes for c in s["clips"])
    enc = subprocess.Popen([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                            "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT_MP4)],
                           stdin=subprocess.PIPE)
    night_txt = text_png("深夜2時、震度6強。", 118, 24, stroke=6)
    black = Image.new("RGB", (W, H))
    rows, t, n_out = [], 0.0, 0
    for s in plan_scenes:
        assert abs(sum(c.dur for c in s["clips"]) - s["dur"]) < 1e-6, f"場面{s['no']} の秒数が合いません"
        canvas = base_canvas(s["text"])
        label = text_png(s["label"], 30, 14, box=(20, 40, 90, 230)) if s.get("label") else None
        for c in s["clips"]:
            nf = int(round(c.dur * FPS))
            reader = Reader(rec, c.a, c.b) if c.kind in ("rec", "night") else None
            fixed = still_map() if c.kind == "map" else title_card() if c.kind == "title" else None
            for i in range(nf):
                u = i / max(1, nf - 1)
                if c.kind == "title":
                    out = fixed
                else:
                    if c.kind == "map":
                        content = fixed
                    else:
                        frame = reader.get(int(round(u * (c.b - c.a) * FPS)))
                        box = night_box(rects["plan_only"], u) if c.kind == "night" else lerp_box(c.cam0, c.cam1, smooth(u))
                        content = view(frame, box)
                        if c.kind == "night":
                            content = ImageEnhance.Brightness(content).enhance(0.3)
                    out = canvas.copy()
                    out.paste(content, ((CW - content.width) // 2, (CH - content.height) // 2))
                    if c.kind == "night":  # 「深夜2時、震度6強。」を大きく（0.4 秒後から浮かび上がる）
                        a = min(1.0, max(0.0, (i / FPS - 0.4) / 0.6))
                        if a > 0:
                            txt = night_txt.copy()
                            txt.putalpha(txt.getchannel("A").point(lambda v: int(v * a)))
                            out.paste(txt, ((W - txt.width) // 2, (CH - txt.height) // 2 - 10), txt)
                    if label:
                        out.paste(label, ((W - label.width) // 2, 16), label)
                if n_out < 15:  # 最初のフェードイン・最後のフェードアウト
                    out = Image.blend(black, out, n_out / 15)
                elif n_out >= total - 18:
                    out = Image.blend(black, out, max(0.0, (total - 1 - n_out) / 18))
                enc.stdin.write(out.tobytes())
                n_out += 1
            if reader:
                reader.close()
        moving = sum(c.dur for c in s["clips"] if c.moving)
        rows.append(f"{s['no']}. {t:5.1f}〜{t + s['dur']:5.1f} 秒（{s['dur']} 秒）{s['title']}"
                    f"（動き・ズームのある時間 {moving:.1f} 秒・止まったまま {s['dur'] - moving:.1f} 秒）")
        t += s["dur"]
        print(rows[-1], flush=True)
    enc.stdin.close()
    enc.wait()
    rows.append(f"合計 {t:.1f} 秒（1920×1080・30fps・音声なし。上 1920×960 に画面、下 120px に字幕の帯）")
    OUT_LIST.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(rows[-1])


def main():
    if "--edit" in sys.argv:
        d = json.loads((WORK / "marks.json").read_text(encoding="utf-8"))
        marks, rects = d["marks"], d["rects"]
    else:
        marks, rects = record()
    edit(marks, rects)
    print(f"保存: {OUT_MP4.name}, {OUT_LIST.name}")


if __name__ == "__main__":
    main()
