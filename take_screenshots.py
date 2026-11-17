"""
Web アプリの画面を Playwright で操作して撮影する（インストール済みの Chrome、1920×1080）

  python app.py を起動した状態で:
  python take_screenshots.py           → デモモード（?demo=1、保存済みの結果を使う）で各画面を撮影
                                         screenshots/ に PNG、判定の演出は連続コマ（anim/）と GIF
  python take_screenshots.py --video   → 上に加えて、デモの一連の操作を動画（webm）でも録画
  python take_screenshots.py --house   → 2階建てのサンプルで、階の切り替え〜判定（階をまたぐ経路）を撮影
  python take_screenshots.py --measure → 1K のサンプルで、冷蔵庫の写真 → 転倒防止策の判定（仮の判定）→ 再判定 → ビフォー・アフター
                                         （写真は test_photos/。PHOTO_FRIDGE の環境変数で差し替え、--gemini で Gemini を実際に呼ぶ）
  python take_screenshots.py --stock   → 1K のサンプルで、備蓄品の写真 → 品名・数量・期限の読み取り（仮の読み取り）→ 日数 → 判定
                                         （写真は PHOTO_WATER / PHOTO_FOOD / PHOTO_BAG で差し替え、--gemini で Gemini を実際に呼ぶ）
  python take_screenshots.py --family  → 2階建てで家族4人＋ペット（寝る位置ごとの判定・家族構成に合わせた備蓄・防災マップ）
  python take_screenshots.py --inspect → 1K で定期点検（前回と今回の写真の比較は仮の指摘・.ics の出力）
  python take_screenshots.py --hazard  → 1K で家の場所（地図とピン）・ハザード情報・備蓄の目安・判定画面のカード・助言・防災マップ
                                         （--gemini で助言を Gemini で作る）
  python take_screenshots.py --warm    → 撮影の準備：通常モードで一通り操作し、助言を Gemini で作って保存しておく（写真は仮の判定）
  python take_screenshots.py --verify  → ?demo=1 だけで 1K と2階建てを最初から最後まで通し、Gemini を呼ばなかったかを確かめる
  python take_screenshots.py --live    → 通常の Gemini 呼び出しを録画する（?live=1）
                                         サンプルの読み込みで検出、助言の生成で Gemini を実際に呼ぶ（無料枠を2回使う）
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = f"http://127.0.0.1:{os.environ.get('PORT', 8765)}"
OUT = Path(__file__).parent / "screenshots"
OUT.mkdir(exist_ok=True)
VIEWPORT = {"width": 1920, "height": 1080}

# 間取り画像上の座標（px）。sample_1k.png（492×1176、make_1k_sample.py：1m = 110px、室内の北西の角が (70, 190)）
def S1K(x_m, y_m):
    return (70 + 110 * x_m, 190 + 110 * y_m)


FRIDGE_XY = S1K(0.35, 2.01)   # 冷蔵庫置場
WATER_XY = S1K(1.72, 0.82)    # 玄関（上がり框の先の床。北側は靴箱）
FOOD_XY = S1K(1.72, 0.57)     # 玄関（同上。水の北）
LIGHT_XY = S1K(2.60, 6.00)    # 洋室の東側
EXT_XY = S1K(1.75, -0.45)     # 玄関ドアの外（共用廊下）
EMPTY_XY = S1K(1.90, 6.60)    # 洋室の空いている所（選択を外すときにクリック）
PLACEMENTS = [
    ("bed", S1K(0.64, 6.36), None),           # 西の壁沿い（壁に重ならないよう少し内側）、頭は北
    ("fridge", FRIDGE_XY, "rotL"),            # 冷蔵庫置場、正面を東へ（倒れると K の通路をふさぐ）
    ("water", WATER_XY, None),
    ("food", FOOD_XY, None),
    ("light", LIGHT_XY, None),
    ("aid", S1K(2.60, 5.00), None),           # 洋室の北東（救急箱）
    ("extinguisher", EXT_XY, None),
]


def wait_server():
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE_URL, timeout=1)
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit("サーバーに接続できません。python app.py を起動してください")


def to_client(page, x, y):
    """画像座標 → 画面座標"""
    return page.evaluate(
        """([x, y]) => {
            const svg = document.getElementById('plan');
            const pt = svg.createSVGPoint(); pt.x = x; pt.y = y;
            const p = pt.matrixTransform(svg.getScreenCTM());
            return [p.x, p.y];
        }""",
        [x, y],
    )


def save_map(page, out_name):
    """「防災マップを印刷」で PDF を受け取り、サーバーが作った確認用の画像も screenshots/ にコピーする"""
    import shutil
    maps = Path(__file__).parent / "webdata" / "maps"
    before = set(maps.glob("*.png")) if maps.exists() else set()
    with page.expect_download(timeout=120_000) as dl:
        page.click("#mapBtn")
    dl.value.save_as(OUT / f"{out_name}.pdf")
    page.wait_for_timeout(500)
    for i, png in enumerate(sorted(set(maps.glob("*.png")) - before), 1):
        shutil.copy(png, OUT / f"{out_name}_p{i}.png")


def reset_house(hid):
    """前回の撮影で保存された家具と手直しを消し、検出直後の状態から撮る"""
    urllib.request.urlopen(urllib.request.Request(f"{BASE_URL}/api/houses/{hid}/reset", method="POST"))


def reset_sample():
    reset_house("sample-1k")


def slow_drag(page, sx, sy, tx, ty, steps=12):
    page.mouse.move(sx, sy)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(sx + (tx - sx) * i / steps, sy + (ty - sy) * i / steps)
        page.wait_for_timeout(15)
    page.mouse.up()


HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"]  # 選んだ枠のつまみの並び（app.js）


def drag_handle(page, label, handle, to_img):
    """一覧から枠を選び（名前は完全一致）、辺のつまみ（"e" など）を画像座標までドラッグ（x の辺は x、y の辺は y だけ動かす）"""
    page.locator("#itemList li").filter(
        has=page.locator(f"xpath=self::li[normalize-space(text())='{label}']")).first.click()
    h = page.locator("rect.handle").nth(HANDLES.index(handle)).bounding_box()
    sx, sy = h["x"] + h["width"] / 2, h["y"] + h["height"] / 2
    tx, ty = to_client(page, to_img, to_img)
    slow_drag(page, sx, sy, tx if handle in ("e", "w") else sx, ty if handle in ("n", "s") else sy)


def load_and_fix(page, shots, detect_timeout=30_000):
    page.click("#sampleBtn")
    page.wait_for_selector("g.box", state="attached", timeout=detect_timeout)
    page.wait_for_timeout(700)
    if shots:
        page.screenshot(path=OUT / "02_detected.png")
        page.evaluate("document.querySelector('.panel').scrollTop = 9999")
        page.wait_for_timeout(200)
        page.screenshot(path=OUT / "02b_connections.png")
        page.evaluate("document.querySelector('.panel').scrollTop = 0")

    # STEP 2：Gemini の読み違い（sample_1k_gemini.json）を直す
    #   K の右の辺 → WC・UB の西の壁（x = 1.6m）、玄関の右の辺 → 靴箱 SB の東の外壁（x = 2.0m。Gemini は土間だけを玄関とした）
    if shots:  # K を選ぶと、右の辺のつまみが東の壁に出る（広すぎる）
        page.locator("#itemList li").filter(
            has=page.locator("xpath=self::li[normalize-space(text())='K']")).first.click()
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / "02c_k_selected.png")
    drag_handle(page, "K", "e", S1K(1.6, 0)[0])
    drag_handle(page, "玄関", "e", S1K(2.0, 0)[0])
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=OUT / "03_fixed.png")


def place_furniture(page, shots):
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    stage = page.locator("#stage").bounding_box()
    for key, (ix, iy), action in PLACEMENTS:
        cx, cy = to_client(page, ix, iy)
        page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage",
                           target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
        if action:
            page.click(f"#{action}")
        page.wait_for_timeout(150)
    # 冷蔵庫を選んだ状態で撮る（編集パネルを見せる）
    fx, fy = to_client(page, *FRIDGE_XY)
    page.mouse.click(fx, fy)
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=OUT / "04_furniture.png")


def frame_ms(f):
    return int(f.stem.split("_")[1][:-2])


def capture_animation(page):
    """判定ボタンを押し、揺れ〜倒れる〜経路表示を連続コマで撮る"""
    frames_dir = OUT / "anim"
    frames_dir.mkdir(exist_ok=True)
    for f in frames_dir.glob("*.png"):
        f.unlink()
    clip = page.locator("#stage").bounding_box()
    page.click("#judgeBtn")
    page.wait_for_selector("rect.fall", state="attached")
    t0 = time.time()
    frames = []
    while time.time() - t0 < 5.4:
        path = frames_dir / f"f{len(frames):02d}_{int((time.time() - t0) * 1000):04d}ms.png"
        page.screenshot(path=path, clip=clip)
        frames.append(path)
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "05_judged.png")
    make_gif(frames, OUT / "05_judge_animation.gif")
    make_sheet(frames, OUT / "05_anim_sheet.png")


def make_gif(frames, out):
    from PIL import Image
    imgs = [Image.open(f).convert("RGB") for f in frames]
    w, h = imgs[0].size
    imgs = [im.resize((w // 2, h // 2)) for im in imgs]
    times = [frame_ms(f) for f in frames]
    durs = [max(40, b - a) for a, b in zip(times, times[1:])] + [2000]
    imgs[0].save(out, save_all=True, append_images=imgs[1:], duration=durs, loop=0, optimize=True)


def make_sheet(frames, out, targets=(400, 1500, 2300, 2900, 3400, 3900, 4400, 5200), crop=(0.25, 0.75), cols=8, tile_h=520):
    """連続コマから代表のコマを並べた一覧画像（cols 列で折り返す）"""
    from PIL import Image, ImageDraw

    from detect_rooms import load_font
    pick = [min(frames, key=lambda f: abs(frame_ms(f) - t)) for t in targets]
    tiles = []
    for f in pick:
        im = Image.open(f).convert("RGB")
        w, h = im.size
        im = im.crop((int(w * crop[0]), int(h * 0.12), int(w * crop[1]), int(h * 0.92)) if cols < 8 else (int(w * crop[0]), 0, int(w * crop[1]), h))
        tiles.append(im.resize((im.width * tile_h // im.height, tile_h)))
    tw = tiles[0].width
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 8), rows * (tile_h + 36)), "white")
    d = ImageDraw.Draw(sheet)
    font = load_font(20)
    for i, (t, f) in enumerate(zip(tiles, pick)):
        x, y = (i % cols) * (tw + 8), (i // cols) * (tile_h + 36)
        sheet.paste(t, (x, y + 32))
        d.text((x + 6, y + 4), f"{frame_ms(f) / 1000:.1f} 秒", fill="black", font=font)
    sheet.save(out)

def demo_run(p, video=False):
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    kw = {"viewport": VIEWPORT}
    if video:
        kw.update(record_video_dir=str(OUT / "video"), record_video_size=VIEWPORT)
    ctx = browser.new_context(**kw)
    page = ctx.new_page()
    shots = not video
    page.goto(f"{BASE_URL}/?demo=1")
    if shots:
        page.screenshot(path=OUT / "01_start.png")
    load_and_fix(page, shots)
    place_furniture(page, shots)
    if video:
        page.wait_for_timeout(600)
        page.click("#judgeBtn")
        page.wait_for_timeout(6000)
        page.click("#toAdvice")
        page.wait_for_selector("#adviceBody > *", timeout=400_000)
        page.wait_for_timeout(2500)
    else:
        capture_animation(page)
        # 拡大（✕ のあたりをホイールで）→ 全体表示に戻す
        hit = page.locator(".xmark circle").first.bounding_box()
        page.mouse.move(hit["x"] + hit["width"] / 2, hit["y"] + hit["height"] / 2)
        for _ in range(5):
            page.mouse.wheel(0, -120)
            page.wait_for_timeout(60)
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / "05b_zoomed.png")
        page.click("#zoomFit")

        # STEP 5：助言（賃貸 → 持ち家）
        page.click("#toAdvice")
        page.wait_for_selector("#adviceBody > *", timeout=400_000)
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / "06_advice_rental.png")
        page.click('#housingSeg button[data-rental="0"]')
        page.wait_for_selector("#adviceLoading", state="hidden", timeout=400_000)
        page.wait_for_selector("#adviceBody > *", timeout=400_000)
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / "07_advice_owned.png")

        # 古い判定結果：家具を動かしてから 4 を開く
        page.click('#stepper li[data-step="3"]')
        fx, fy = to_client(page, *FRIDGE_XY)
        slow_drag(page, fx, fy, fx, fy - 6)
        page.click('#stepper li[data-step="4"]')
        page.wait_for_timeout(300)
        page.screenshot(path=OUT / "08_stale.png")
    ctx.close()
    browser.close()


def live_run(p):
    """通常モードで Gemini を実際に呼ぶ場面の録画（検出・助言とも保存済みの結果を使わない）"""
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    ctx = browser.new_context(viewport=VIEWPORT, record_video_dir=str(OUT / "video_live"), record_video_size=VIEWPORT)
    page = ctx.new_page()
    page.goto(f"{BASE_URL}/?live=1")
    page.wait_for_timeout(1000)
    t = time.time()
    load_and_fix(page, shots=False, detect_timeout=600_000)
    print(f"検出: {time.time() - t:.0f} 秒")
    page.screenshot(path=OUT / "live_02_detected.png")
    place_furniture(page, shots=False)
    page.click("#judgeBtn")
    page.wait_for_timeout(6000)
    page.click("#toAdvice")
    page.wait_for_timeout(1500)
    page.screenshot(path=OUT / "live_06_advice_loading.png")
    t = time.time()
    page.wait_for_selector("#adviceBody > *", timeout=600_000)
    print(f"助言: {time.time() - t:.0f} 秒")
    page.wait_for_timeout(3000)
    page.screenshot(path=OUT / "live_06_advice.png")
    ctx.close()
    browser.close()


# 一軒家のサンプル：階ごとの配置（その階の画像の px）
HOUSE_PLACEMENTS = {
    "2F": [("bed", (300, 440), None), ("chest", (455, 345), "rotR"), ("light", (250, 330), None)],
    "1F": [("cupboard", (440, 330), None), ("water", (420, 420), None), ("food", (600, 500), None), ("aid", (200, 420), None)],
}
HOUSE_STOCK = {"2F": [((250, 330), "stock_water.png")], "1F": [((420, 420), "stock_water.png"), ((600, 500), "stock_food.png")]}


def house_run(p):
    """2階建てのサンプル：階の切り替え → 家具を置く → 判定（階をまたぐ経路）"""
    reset_house("sample-house")
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page(viewport=VIEWPORT)
    page.goto(f"{BASE_URL}/?demo=1&mock=1")
    page.click("#sampleHouseBtn")
    page.wait_for_selector("g.box", state="attached")
    page.wait_for_timeout(600)
    page.screenshot(path=OUT / "h01_1f_boxes.png")
    page.click('#floorTabs button[data-i="1"]')
    page.wait_for_timeout(400)
    page.evaluate("document.querySelector('.panel').scrollTop = 9999")
    page.wait_for_timeout(200)
    page.screenshot(path=OUT / "h02_2f_boxes.png")
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    for fi, fid in ((1, "2F"), (0, "1F")):
        page.click(f'#floorTabs button[data-i="{fi}"]')
        page.wait_for_timeout(300)
        stage = page.locator("#stage").bounding_box()
        for key, (ix, iy), action in HOUSE_PLACEMENTS[fid]:
            cx, cy = to_client(page, ix, iy)
            page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage",
                               target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
            if action:
                page.click(f"#{action}")
            page.wait_for_timeout(150)
        for xy, photo in HOUSE_STOCK[fid]:
            read_stock(page, xy, Path(__file__).parent / "test_photos" / photo, None)
        if fid == "2F":
            page.mouse.click(*to_client(page, 455, 345))
            page.wait_for_timeout(200)
            page.screenshot(path=OUT / "h03_2f_furniture.png")
    # 家族構成（大人2・子ども1・乳幼児1）
    for k, v in (("adult", 2), ("child", 1), ("infant", 1)):
        page.fill(f'[data-hh="{k}"]', str(v))
        page.dispatch_event(f'[data-hh="{k}"]', "change")
        page.wait_for_timeout(100)
    page.screenshot(path=OUT / "h04_1f_furniture.png")

    frames_dir = OUT / "anim_house"
    frames_dir.mkdir(exist_ok=True)
    for f in frames_dir.glob("*.png"):
        f.unlink()
    clip = page.locator("#stage").bounding_box()
    page.click("#judgeBtn")
    page.wait_for_selector("rect.fall", state="attached")
    t0 = time.time()
    frames = []
    while time.time() - t0 < 6.0:
        path = frames_dir / f"f{len(frames):02d}_{int((time.time() - t0) * 1000):04d}ms.png"
        page.screenshot(path=path, clip=clip)
        frames.append(path)
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "h05_judged.png")
    make_gif(frames, OUT / "h05_judge_animation.gif")
    make_sheet(frames, OUT / "h05_anim_sheet.png", targets=(400, 1500, 2300, 2900, 3500, 4200, 4900, 5800), crop=(0.0, 1.0), cols=4, tile_h=380)
    save_map(page, "map_house")
    browser.close()


def capture_frames(page, start, out_dir, seconds, clip):
    """ボタンを押してから seconds 秒、連続でスクリーンショットを撮る"""
    out_dir.mkdir(exist_ok=True)
    for f in out_dir.glob("*.png"):
        f.unlink()
    page.click(start)
    t0 = time.time()
    frames = []
    while time.time() - t0 < seconds:
        path = out_dir / f"f{len(frames):02d}_{int((time.time() - t0) * 1000):04d}ms.png"
        page.screenshot(path=path, clip=clip)
        frames.append(path)
    return frames


def attach_and_analyze(page, img_xy, photo, shot):
    page.mouse.click(*to_client(page, *img_xy))
    page.wait_for_selector("#measureBox:not([hidden])")
    page.set_input_files("#photoInput", str(photo))
    page.wait_for_selector("#photoList .ph img")
    page.wait_for_timeout(300)
    page.click("#analyzeBtn")
    page.wait_for_selector("#measureResult .m-head", timeout=400_000)
    page.wait_for_timeout(400)
    if shot:
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#measureBox').offsetTop - 80")
        page.wait_for_timeout(200)
        page.screenshot(path=OUT / shot)


def measure_run(p):
    """B. 転倒防止策：対策前の判定 → 写真 → 判定（仮）→ 対策後の判定 → ビフォー・アフター"""
    use_gemini = "--gemini" in sys.argv
    photos = Path(__file__).parent / "test_photos"
    fridge = Path(os.environ.get("PHOTO_FRIDGE", photos / "fridge_belt.png"))
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page(viewport=VIEWPORT)
    page.goto(f"{BASE_URL}/?demo=1" + ("" if use_gemini else "&mock=1"))
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    # 対策前の判定
    page.click("#judgeBtn")
    page.wait_for_timeout(6000)
    page.screenshot(path=OUT / "b00_before_judged.png")
    # 写真を付けて判定
    page.click("#backTo3")
    page.wait_for_timeout(300)
    attach_and_analyze(page, FRIDGE_XY, fridge, "b01_fridge_measure.png")
    page.mouse.click(*to_client(page, *EMPTY_XY))  # 選択を外す
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "b03_shields.png")
    # 対策後の判定（演出を連続コマで）
    clip = page.locator("#stage").bounding_box()
    frames = capture_frames(page, "#judgeBtn", OUT / "anim_after", 5.5, clip)
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "b04_after_judged.png")
    make_sheet(frames, OUT / "b04_after_sheet.png", targets=(400, 1000, 1600, 2400, 3200, 4000, 4800, 5400))
    # ビフォー・アフター
    page.click("#compareBtn")
    page.wait_for_selector("#compareStage:not([hidden])")
    t0 = time.time()
    cframes = []
    (OUT / "anim_compare").mkdir(exist_ok=True)
    for f in (OUT / "anim_compare").glob("*.png"):
        f.unlink()
    while time.time() - t0 < 6.0:
        path = OUT / "anim_compare" / f"f{len(cframes):02d}_{int((time.time() - t0) * 1000):04d}ms.png"
        page.screenshot(path=path, clip=clip)
        cframes.append(path)
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "b05_compare.png")
    make_gif(cframes, OUT / "b05_compare_animation.gif")
    make_sheet(cframes, OUT / "b05_compare_sheet.png", targets=(300, 1200, 2000, 2800, 3600, 4400, 5200, 5900),
               crop=(0.0, 1.0), cols=4, tile_h=380)
    browser.close()


def read_stock(page, img_xy, photo, shot):
    page.mouse.click(*to_client(page, *img_xy))
    page.wait_for_selector("#stockBox:not([hidden])")
    page.set_input_files("#stockInput", str(photo))
    page.wait_for_selector("#stockPhotos .ph img")
    page.click("#stockReadBtn")
    page.wait_for_function("document.querySelector('#stockReadBtn').textContent.indexOf('読み取っています') < 0", timeout=400_000)
    page.wait_for_selector("#stockItems table", timeout=400_000)
    page.wait_for_timeout(400)
    if shot:
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockBox').offsetTop - 120")
        page.wait_for_timeout(200)
        page.screenshot(path=OUT / shot)


def stock_run(p):
    """C. 備蓄品：写真 → 読み取り（仮）→ 日数・期限 → 判定（地震後に使える日数）"""
    use_gemini = "--gemini" in sys.argv
    photos = Path(__file__).parent / "test_photos"
    water = Path(os.environ.get("PHOTO_WATER", photos / "stock_water.png"))
    food = Path(os.environ.get("PHOTO_FOOD", photos / "stock_food.png"))
    bag = Path(os.environ.get("PHOTO_BAG", photos / "stock_water.png"))
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page(viewport=VIEWPORT)
    page.goto(f"{BASE_URL}/?demo=1" + ("" if use_gemini else "&mock=1"))
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    read_stock(page, WATER_XY, water, "c01_water_read.png")    # 玄関の水
    read_stock(page, FOOD_XY, food, "c02_food_read.png")      # 玄関の非常食
    read_stock(page, LIGHT_XY, bag, None)                      # 寝室の懐中電灯の袋（仮の読み取りでは水 2L×2・電池など）
    page.mouse.click(*to_client(page, *EMPTY_XY))  # 選択を外す
    page.wait_for_timeout(300)
    page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockSummary').offsetTop - 60")
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "c03_summary.png")
    page.click("#judgeBtn")
    page.wait_for_timeout(6500)
    page.screenshot(path=OUT / "c04_judged.png")
    save_map(page, "map_1k")
    browser.close()


def drop(page, key, ix, iy, action=None, who=None, dims=None):
    stage = page.locator("#stage").bounding_box()
    cx, cy = to_client(page, ix, iy)
    page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage", target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
    if action:
        page.click(f"#{action}")
    if dims:
        for k, v in dims.items():
            page.fill(f"#obj{k}", str(v))
    if who:
        page.select_option("#bedWho", who)
    page.wait_for_timeout(150)


def set_household(page, **hh):
    for k, v in hh.items():
        page.fill(f'[data-hh="{k}"]', str(v))
        page.dispatch_event(f'[data-hh="{k}"]', "change")
        page.wait_for_timeout(100)


def family_run(p):
    """E. 家族全員の寝る位置（2階建て）：大人・乳幼児（主寝室）、子ども（北東の洋室）、高齢者（1F 和室）"""
    photos = Path(__file__).parent / "test_photos"
    reset_house("sample-house")
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page(viewport=VIEWPORT)
    page.goto(f"{BASE_URL}/?demo=1&mock=1")
    page.click("#sampleHouseBtn")
    page.wait_for_selector("g.box", state="attached")
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    page.click('#floorTabs button[data-i="1"]')   # 2F
    page.wait_for_timeout(300)
    drop(page, "bed", 300, 440, who="adult")
    drop(page, "bed", 380, 480, who="infant", dims={"W": 0.7, "D": 1.2})
    drop(page, "chest", 455, 345, "rotR")
    drop(page, "bed", 520, 140, who="child")
    drop(page, "chest", 380, 215, "rotL")
    drop(page, "light", 250, 330)
    read_stock(page, (250, 330), photos / "stock_water.png", None)
    page.click('#floorTabs button[data-i="0"]')   # 1F
    page.wait_for_timeout(300)
    drop(page, "bed", 470, 150, "rotL", who="elder")
    drop(page, "cupboard", 440, 330)
    drop(page, "water", 420, 420)
    drop(page, "food", 600, 500)
    drop(page, "aid", 200, 420)
    read_stock(page, (420, 420), photos / "stock_water.png", None)
    read_stock(page, (600, 500), photos / "stock_food.png", None)
    page.mouse.click(*to_client(page, 300, 600))
    set_household(page, adult=2, child=1, infant=1, elder=1, pet=1)
    page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockSummary').offsetTop - 60")
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "e01_family_needs.png")
    page.click("#judgeBtn")
    page.wait_for_timeout(11000)
    page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('.family').offsetTop - 80")
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "e02_family_judged.png")
    # 子どもの寝る位置を選ぶ
    page.locator(".fam", has_text="子ども").first.click()
    page.wait_for_timeout(500)
    page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('.family').offsetTop - 80")
    page.screenshot(path=OUT / "e03_child_selected.png")
    save_map(page, "map_family")
    browser.close()


def inspect_run(p):
    """E. 定期点検（1K）：転倒防止策・備蓄品の写真を登録 → 点検の画面で今回の写真と比べる（仮の指摘）→ .ics"""
    photos = Path(__file__).parent / "test_photos"
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
    page = ctx.new_page()
    page.goto(f"{BASE_URL}/?demo=1&mock=1")
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    attach_and_analyze(page, FRIDGE_XY, photos / "fridge_belt.png", None)
    read_stock(page, WATER_XY, photos / "stock_water.png", None)
    read_stock(page, FOOD_XY, photos / "stock_food.png", None)
    page.click('#stepper li[data-step="6"]')
    page.wait_for_timeout(400)
    page.screenshot(path=OUT / "e04_inspect.png")
    # 今回の写真を付けて比べる（冷蔵庫・水）
    for name, photo in (("冷蔵庫", "fridge_belt.png"), ("水", "stock_water.png")):
        card = page.locator(".insp").filter(has=page.locator(".insp-head b", has_text=name)).first
        oid = card.get_attribute("data-id")
        page.click(f'.insp[data-id="{oid}"] .insp-add')
        page.set_input_files("#inspInput", str(photos / photo))
        page.wait_for_selector(f'.insp[data-id="{oid}"] .insp-photos figure:nth-of-type(2)')
        page.click(f'.insp[data-id="{oid}"] .insp-run')
        page.wait_for_selector(f'.insp[data-id="{oid}"] .insp-res', timeout=400_000)
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "e05_inspect_result.png")
    page.evaluate("document.querySelector('.panel').scrollTop = 9999")
    page.wait_for_timeout(200)
    page.screenshot(path=OUT / "e06_inspect_expiry.png")
    with page.expect_download() as dl:
        page.click("#icsBtn")
    dl.value.save_as(OUT / "bousai_tenken.ics")
    browser.close()


def hazard_run(p):
    """F. 家の場所とハザード（1K のサンプル。デモ用の地点とハザード情報は保存済み）"""
    photos = Path(__file__).parent / "test_photos"
    use_gemini = "--gemini" in sys.argv
    reset_sample()
    browser = p.chromium.launch(channel="chrome")
    ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
    page = ctx.new_page()
    page.goto(f"{BASE_URL}/?mock=1" if use_gemini else f"{BASE_URL}/?demo=1&mock=1")
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    read_stock(page, WATER_XY, photos / "stock_water.png", None)
    read_stock(page, FOOD_XY, photos / "stock_food.png", None)
    read_stock(page, LIGHT_XY, photos / "stock_water.png", None)
    # 家の場所（地図とピン）
    page.click('#stepper li[data-step="7"]')
    page.wait_for_selector(".leaflet-marker-icon", timeout=20_000)
    page.check("#floodLayer")
    page.wait_for_timeout(3500)   # 地理院タイル・浸水想定のタイルの読み込み
    page.screenshot(path=OUT / "f01_location.png")
    # 備蓄の目安（浸水継続時間で引き上げ）
    page.click('#stepper li[data-step="3"]')
    page.wait_for_timeout(500)
    page.mouse.click(*to_client(page, *EMPTY_XY))
    page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockSummary').offsetTop - 60")
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "f02_stock_target.png")
    # 判定画面のカード
    page.click("#judgeBtn")
    page.wait_for_timeout(7500)
    page.evaluate("document.querySelector('.panel').scrollTop = 0")
    page.screenshot(path=OUT / "f03_judged_hazard.png")
    save_map(page, "map_hazard_1k")
    # 助言（ハザード情報を含めて）
    page.click("#toAdvice")
    page.wait_for_selector("#adviceBody > *", timeout=600_000)
    page.wait_for_timeout(500)
    page.screenshot(path=OUT / "f04_advice.png")
    text = page.inner_text("#adviceBody")
    (OUT / "f04_advice.txt").write_text(text + "\n\n" + page.inner_text("#adviceMeta"), encoding="utf-8")
    browser.close()


def full_1k(page, base, log):
    """1K：読み込み → 枠 → 家具 → 判定（対策前）→ 写真で対策 → 備蓄の写真 → 判定（対策後）→ ビフォー・アフター → 助言 → 地図 → 点検 → 家の場所"""
    photos = Path(__file__).parent / "test_photos"
    page.goto(f"{BASE_URL}/{base}")
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    page.click("#judgeBtn"); page.wait_for_timeout(7000); log("1K 判定（対策前）")
    page.click("#backTo3"); page.wait_for_timeout(300)
    attach_and_analyze(page, FRIDGE_XY, photos / "fridge_belt.png", None)
    log("1K 写真で対策の判定：" + page.inner_text("#measureResult .m-src"))
    read_stock(page, WATER_XY, photos / "stock_water.png", None)
    read_stock(page, FOOD_XY, photos / "stock_food.png", None)
    read_stock(page, LIGHT_XY, photos / "stock_water.png", None)
    log("1K 備蓄の読み取り：" + page.inner_text("#stockMeta"))
    page.mouse.click(*to_client(page, *EMPTY_XY))
    page.click("#judgeBtn"); page.wait_for_timeout(7000); log("1K 判定（対策後）")
    page.click("#compareBtn"); page.wait_for_timeout(6500); log("1K ビフォー・アフター：" + page.inner_text("#cmpSummary"))
    page.click("#cmpClose"); page.wait_for_timeout(500)
    page.click("#toAdvice"); page.wait_for_selector("#adviceBody > *", timeout=600_000); page.wait_for_timeout(300)
    log("1K 助言：" + page.inner_text("#adviceMeta") + (" ／ " + page.inner_text("#adviceNotice") if page.is_visible("#adviceNotice") else ""))
    with page.expect_download(timeout=120_000) as dl:
        page.click("#mapBtn2")
    log("1K 防災マップ：" + dl.value.suggested_filename)
    page.click('#stepper li[data-step="6"]'); page.wait_for_timeout(400)
    card = page.locator(".insp").filter(has=page.locator(".insp-head b", has_text="冷蔵庫")).first
    oid = card.get_attribute("data-id")
    page.click(f'.insp[data-id="{oid}"] .insp-add')
    page.set_input_files("#inspInput", str(photos / "fridge_belt.png"))
    page.wait_for_selector(f'.insp[data-id="{oid}"] .insp-photos figure:nth-of-type(2)')
    page.click(f'.insp[data-id="{oid}"] .insp-run')
    page.wait_for_selector(f'.insp[data-id="{oid}"] .insp-res', timeout=600_000)
    log("1K 点検：" + page.inner_text(f'.insp[data-id="{oid}"] .insp-res .m-src'))
    page.click('#stepper li[data-step="7"]'); page.wait_for_timeout(1500)
    log("1K 家の場所：" + page.inner_text("#hzResult").split("\n")[0])


def full_house(page, base, log):
    """2階建て：家族の寝る位置 → 備蓄 → 判定（階をまたぐ）→ 助言 → 地図"""
    photos = Path(__file__).parent / "test_photos"
    page.goto(f"{BASE_URL}/{base}")
    page.click("#sampleHouseBtn")
    page.wait_for_selector("g.box", state="attached")
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    page.click('#floorTabs button[data-i="1"]'); page.wait_for_timeout(300)
    drop(page, "bed", 300, 440, who="adult")
    drop(page, "bed", 380, 480, who="infant", dims={"W": 0.7, "D": 1.2})
    drop(page, "chest", 455, 345, "rotR")
    drop(page, "bed", 520, 140, who="child")
    drop(page, "chest", 380, 215, "rotL")
    drop(page, "light", 250, 330)
    read_stock(page, (250, 330), photos / "stock_water.png", None)
    page.click('#floorTabs button[data-i="0"]'); page.wait_for_timeout(300)
    drop(page, "bed", 470, 150, "rotL", who="elder")
    drop(page, "cupboard", 440, 330)
    drop(page, "water", 420, 420)
    drop(page, "food", 600, 500)
    drop(page, "aid", 200, 420)
    read_stock(page, (420, 420), photos / "stock_water.png", None)
    read_stock(page, (600, 500), photos / "stock_food.png", None)
    page.mouse.click(*to_client(page, 300, 600))
    set_household(page, adult=2, child=1, infant=1, elder=1, pet=1)
    page.click("#judgeBtn"); page.wait_for_timeout(11000); log("2階建て 判定：" + page.inner_text("#judgeSummary"))
    page.click("#toAdvice"); page.wait_for_selector("#adviceBody > *", timeout=600_000); page.wait_for_timeout(300)
    log("2階建て 助言：" + page.inner_text("#adviceMeta") + (" ／ " + page.inner_text("#adviceNotice") if page.is_visible("#adviceNotice") else ""))
    with page.expect_download(timeout=120_000) as dl:
        page.click("#mapBtn2")
    log("2階建て 防災マップ：" + dl.value.suggested_filename)


# 設備・防災用品の配置（1K）
# 消火器は PLACEMENTS で共用廊下（玄関ドアの外）に置いてある
ALARM_XY = S1K(2.10, 7.00)
BAG_XY = S1K(0.95, 0.50)
EQUIP_1K = [
    ("alarm", ALARM_XY),            # 洋室の天井
    ("breaker", S1K(1.85, 0.92)),   # 玄関
    ("gas", S1K(0.80, 3.60)),       # コンロの横
    ("valve", S1K(0.25, 0.50)),     # MB（メーターボックス）の中
    ("bag", BAG_XY),                # 玄関の土間
    ("shoes", S1K(1.25, 5.90)),     # ベッドの横
]


def read_label(page, img_xy, photo, shot):
    page.mouse.click(*to_client(page, *img_xy))
    page.wait_for_selector("#labelBox:not([hidden])")
    page.set_input_files("#labelInput", str(photo))
    page.wait_for_selector("#labelPhotos .ph img")
    page.click("#labelReadBtn")
    page.wait_for_function("document.querySelector('#labelReadBtn').textContent.indexOf('読み取っています') < 0", timeout=400_000)
    page.wait_for_timeout(400)
    if shot:
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#objEditor').offsetTop - 80")
        page.wait_for_timeout(200)
        page.screenshot(path=OUT / shot)


def equip_run(p):
    """火災への備え：設備・防災用品を置く → ラベル・中身の読み取り（仮）→ 判定 → 防災マップ（1K と2階建て）"""
    photos = Path(__file__).parent / "test_photos"
    browser = p.chromium.launch(channel="chrome")
    ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
    page = ctx.new_page()
    # 1K
    reset_house("sample-1k")
    page.goto(f"{BASE_URL}/?demo=1&mock=1")
    load_and_fix(page, shots=False)
    place_furniture(page, shots=False)
    for key, (x, y) in EQUIP_1K:
        drop(page, key, x, y)
    page.mouse.click(*to_client(page, *EMPTY_XY))
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "eq_01_placed.png")
    read_label(page, EXT_XY, photos / "extinguisher_label.png", "eq_02_extinguisher_label.png")
    read_label(page, ALARM_XY, photos / "alarm_label.png", "eq_03_alarm_label.png")
    read_stock(page, BAG_XY, photos / "bag.png", "eq_04_bag_stock.png")
    page.mouse.click(*to_client(page, *EMPTY_XY))
    page.click("#judgeBtn")
    page.wait_for_timeout(7000)
    page.screenshot(path=OUT / "eq_05_judge_1k.png")
    page.evaluate("document.querySelector('.panel').scrollTop = 9999")
    page.wait_for_timeout(200)
    page.screenshot(path=OUT / "eq_06_judge_1k_cards.png")
    save_map(page, "eq_map_1k")
    page.click('#stepper li[data-step="6"]')
    page.wait_for_timeout(400)
    page.evaluate("document.querySelector('.panel').scrollTop = 9999")
    page.wait_for_timeout(200)
    page.screenshot(path=OUT / "eq_07_inspect_expiry.png")
    # 2階建て：警報器は主寝室だけ（子ども部屋・高齢者の和室・階段は未設置）
    reset_house("sample-house")
    page.goto(f"{BASE_URL}/?demo=1&mock=1")
    page.click("#sampleHouseBtn")
    page.wait_for_selector("g.box", state="attached")
    page.click("#confirmBtn")
    page.wait_for_selector("#paletteFurniture .pal")
    page.click('#floorTabs button[data-i="1"]'); page.wait_for_timeout(300)
    drop(page, "bed", 300, 440, who="adult")
    drop(page, "bed", 520, 140, who="child")
    drop(page, "chest", 455, 345, "rotR")
    drop(page, "alarm", 330, 400)
    drop(page, "shoes", 345, 505)
    page.click('#floorTabs button[data-i="0"]'); page.wait_for_timeout(300)
    drop(page, "bed", 470, 150, "rotL", who="elder")
    drop(page, "extinguisher", 300, 360)
    drop(page, "breaker", 150, 450)
    drop(page, "bag", 150, 505)
    drop(page, "gas", 380, 315)
    drop(page, "water", 420, 420)
    page.mouse.click(*to_client(page, 300, 600))
    page.click("#judgeBtn")
    page.wait_for_timeout(11000)
    page.evaluate("document.querySelector('.panel').scrollTop = 9999")
    page.wait_for_timeout(200)
    page.screenshot(path=OUT / "eq_08_judge_house_cards.png")
    save_map(page, "eq_map_house")
    browser.close()


def gemini_calls():
    """サーバーのログ（環境変数 SERVER_LOG）にある Gemini の呼び出し回数"""
    path = os.environ.get("SERVER_LOG")
    if not path or not Path(path).exists():
        return None
    return Path(path).read_text(encoding="utf-8", errors="ignore").count("で呼び出し中")


def verify_run(p, warm=False):
    lines = []
    log = lambda m: (print(m), lines.append(m))  # noqa: E731
    base = "?mock=1" if warm else "?demo=1"
    before = gemini_calls()
    for flow, hid in ((full_1k, "sample-1k"), (full_house, "sample-house")):
        reset_house(hid)
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        flow(page, base, log)
        if errors:
            log("画面のエラー：" + " / ".join(errors))
        browser.close()
    after = gemini_calls()
    log(f"Gemini の呼び出し（サーバーのログ）：{'不明' if before is None else after - before} 回")
    (OUT / ("warm_log.txt" if warm else "verify_log.txt")).write_text("\n".join(lines), encoding="utf-8")


def main():
    wait_server()
    with sync_playwright() as p:
        if "--warm" in sys.argv:
            verify_run(p, warm=True)
        elif "--equip" in sys.argv:
            equip_run(p)
        elif "--verify" in sys.argv:
            verify_run(p)
        elif "--live" in sys.argv:
            live_run(p)
        elif "--hazard" in sys.argv:
            hazard_run(p)
        elif "--family" in sys.argv:
            family_run(p)
        elif "--inspect" in sys.argv:
            inspect_run(p)
        elif "--stock" in sys.argv:
            stock_run(p)
        elif "--measure" in sys.argv:
            measure_run(p)
        elif "--house" in sys.argv:
            house_run(p)
        else:
            demo_run(p)
            if "--video" in sys.argv:
                demo_run(p, video=True)
    print("保存:", ", ".join(sorted(f.name for f in OUT.glob("*.*"))))


if __name__ == "__main__":
    main()
