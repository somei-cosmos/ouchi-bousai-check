"""
応募動画の試作版（90秒以内）を作る。?demo=1 を Playwright で自動操作して録画し、ffmpeg で場面ごとに切り出してつなぐ

  python make_draft_video.py            → 録画 → 編集（draft_video.mp4 と draft_video_scenes.txt）
  python make_draft_video.py --edit     → 録画はせず、前回の録画（screenshots/draft/）から編集だけやり直す

・サーバー（python app.py）を起動しておく。?demo=1 なので Gemini は呼ばない（保存済みの結果と仮の画像を使う）
・ffmpeg は imageio-ffmpeg に入っているものを使う（pip install -r requirements-dev.txt）
・字幕は Pillow で透明な PNG にして重ねる（白文字・黒のふち）。ナレーションの文をそのまま字幕にする
・出力はすべて git に入れない（.gitignore）
"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

import take_screenshots as ts
from mapgen import font as jp_font

ROOT = Path(__file__).parent
WORK = ROOT / "screenshots" / "draft"
OUT_MP4 = ROOT / "draft_video.mp4"
OUT_LIST = ROOT / "draft_video_scenes.txt"
W, H, FPS = 1920, 1080, 30
PHOTOS = ROOT / "test_photos"

# ---------- 台本 ----------
# segs：録画の区間（開始の印, 終了の印, 速さ）。速さは 1 = 等速。足りない分は最後のコマを止めて伸ばす
SCENES = [
    {"no": 1, "title": "課題", "dur": 8,
     "segs": [("s1_a", "s1_b", 1.0)],
     "text": "深夜2時、震度6強。\n真っ暗な部屋から、あなたは玄関まで逃げられますか？"},
    {"no": 2, "title": "Gemini が間取り図を読む", "dur": 12,
     "segs": [("s2_a", "s2_boxes", 1.0), ("s2_boxes", "s2_b", 1.25)],
     "label": "Gemini が部屋・ドア・つながりを読み取る（実際は約1〜2分）",
     "text": "間取り図を渡すと、Gemini が部屋やドア、\nどこがつながっているかまで読み取ります。"},
    {"no": 3, "title": "家具と備蓄を置く", "dur": 10,
     "segs": [("s3_a", "s3_placed", 1.6), ("s3_stock", "s3_b", 1.0)],
     "text": "家具や備蓄を置き、備蓄品は写真から\nGemini が数と期限を読み取ります。"},
    {"no": 4, "title": "地震の判定（対策前）", "dur": 15,
     "segs": [("s4_a", "s4_b", 1.0)],
     "text": "冷蔵庫が倒れると、玄関への唯一の通路がふさがり、\n玄関の水にも届きません。"},
    {"no": 5, "title": "写真で対策を確認", "dur": 12,
     "segs": [("s5_a", "s5_b", 1.0)],
     "text": "対策した写真を撮ると、Gemini が\n固定具の種類と取り付けを確かめます。"},
    {"no": 6, "title": "対策の前と後", "dur": 15,
     "segs": [("s6_a", "s6_cmp", 1.5), ("s6_cmp", "s6_b", 1.0)],
     "text": "もう一度揺らすと、冷蔵庫は倒れず、\n玄関まで逃げられるようになりました。"},
    {"no": 7, "title": "Gemini の助言", "dur": 10,
     "segs": [("s7_a", "s7_b", 1.0)],
     "text": "判定とハザード情報をもとに、賃貸でもできる\n次の対策を Gemini が提案します。"},
    {"no": 8, "title": "締め", "dur": 8,
     "segs": "ending",
     "text": "印刷して貼れる防災マップと、定期点検で、\nわが家の防災を続けられます。"},
]


# ---------- 録画 ----------
def record():
    from playwright.sync_api import sync_playwright

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    ts.wait_server()
    ts.reset_sample()
    marks = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": W, "height": H}, accept_downloads=True,
                                  record_video_dir=str(WORK), record_video_size={"width": W, "height": H})
        page = ctx.new_page()
        t0 = time.time()
        mark = lambda name: marks.__setitem__(name, round(time.time() - t0, 2))  # noqa: E731
        wait = page.wait_for_timeout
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

        # 場面2：読み込み → 枠 → K を選ぶ（右の辺のつまみが東の壁に出ている）→ ドラッグで直す
        mark("s2_a")
        wait(600)
        page.click("#sampleBtn")
        page.wait_for_selector("g.box", state="attached")
        mark("s2_boxes")
        wait(1500)
        page.locator("#itemList li").filter(
            has=page.locator("xpath=self::li[normalize-space(text())='K']")).first.click()
        wait(1600)
        h = page.locator("rect.handle").nth(ts.HANDLES.index("e")).bounding_box()
        sx, sy = h["x"] + h["width"] / 2, h["y"] + h["height"] / 2
        tx, _ = ts.to_client(page, ts.S1K(1.6, 0)[0], 0)
        ts.slow_drag(page, sx, sy, tx, sy, steps=45)
        wait(900)
        ts.drag_handle(page, "玄関", "e", ts.S1K(3.2, 0)[0])
        wait(900)
        mark("s2_b")

        # 場面3：家具と備蓄を置く → 水の写真を読み取る
        page.click("#confirmBtn")
        page.wait_for_selector("#paletteFurniture .pal")
        mark("s3_a")
        stage = page.locator("#stage").bounding_box()
        for key, (ix, iy), action in ts.PLACEMENTS:
            cx, cy = ts.to_client(page, ix, iy)
            page.drag_and_drop(f'.pal[data-key="{key}"]', "#stage",
                               target_position={"x": cx - stage["x"], "y": cy - stage["y"]})
            if action:
                page.click(f"#{action}")
            wait(450)
        mark("s3_placed")
        # 録画で見せるのは非常食（保存済みの Gemini の読み取りがある写真）
        page.mouse.click(*ts.to_client(page, *ts.FOOD_XY))
        page.wait_for_selector("#stockBox:not([hidden])")
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockBox').offsetTop - 120")
        mark("s3_stock")
        wait(500)
        page.set_input_files("#stockInput", str(PHOTOS / "stock_food.png"))
        page.wait_for_selector("#stockPhotos .ph img")
        wait(700)
        page.click("#stockReadBtn")
        page.wait_for_selector("#stockItems table", timeout=60_000)
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#stockBox').offsetTop - 120")
        wait(2800)
        mark("s3_b")
        marks["stock_src"] = page.inner_text("#stockMeta")
        # 水・懐中電灯の袋も読み取っておく（録画には使わない。--verify と同じ配置にして、保存済みの助言と一致させる）
        ts.read_stock(page, ts.WATER_XY, PHOTOS / "stock_water.png", None)
        ts.read_stock(page, ts.LIGHT_XY, PHOTOS / "stock_water.png", None)

        # 場面1の素材：判定前の間取り（家具を置いた状態）
        page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
        page.evaluate("document.querySelector('.panel').scrollTop = 0")
        wait(500)
        mark("s1_a")
        wait(3000)
        mark("s1_b")

        # 場面4：判定（対策前）→ カード
        page.hover("#judgeBtn")
        mark("s4_a")
        wait(900)
        page.click("#judgeBtn")
        wait(6800)
        for y in range(0, 900, 30):  # カード（玄関へ行けない・備蓄に届かない）まで下へ
            page.evaluate(f"document.querySelector('.panel').scrollTop = {y}")
            wait(40)
        wait(2500)
        mark("s4_b")
        marks["judge_cards"] = page.inner_text("#judgeCards")

        # 場面5：冷蔵庫に対策の写真 → Gemini の判定（保存済み）→ 盾のマーク
        page.click("#backTo3")
        wait(400)
        mark("s5_a")
        page.mouse.click(*ts.to_client(page, *ts.FRIDGE_XY))
        page.wait_for_selector("#measureBox:not([hidden])")
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#measureBox').offsetTop - 80")
        wait(700)
        page.set_input_files("#photoInput", str(PHOTOS / "fridge_belt.png"))
        page.wait_for_selector("#photoList .ph img")
        wait(800)
        page.click("#analyzeBtn")
        page.wait_for_selector("#measureResult .m-head", timeout=60_000)
        page.evaluate("document.querySelector('.panel').scrollTop = document.querySelector('#measureBox').offsetTop - 80")
        wait(3200)
        marks["measure_src"] = page.inner_text("#measureResult .m-src")
        page.mouse.click(*ts.to_client(page, *ts.EMPTY_XY))
        wait(2200)
        mark("s5_b")

        # 場面6：再判定 → 対策の前と後
        mark("s6_a")
        page.click("#judgeBtn")
        wait(6500)
        page.click("#compareBtn")
        page.wait_for_selector("#compareStage:not([hidden])")
        mark("s6_cmp")
        wait(7500)
        mark("s6_b")
        marks["compare"] = page.inner_text("#cmpSummary")

        # 場面7：助言（賃貸）
        page.click("#cmpClose")
        wait(400)
        page.click("#toAdvice")
        page.wait_for_selector("#adviceBody > *", timeout=60_000)
        wait(300)
        mark("s7_a")
        wait(2500)
        for y in range(0, 700, 12):
            page.evaluate(f"document.querySelector('.panel').scrollTop = {y}")
            wait(60)
        wait(1500)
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
    (WORK / "marks.json").write_text(json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8")
    ts.reset_sample()
    return marks


# ---------- 字幕・静止画 ----------
def cap_font(size):
    """字幕のフォント。BIZ UDPゴシック（英字の幅が字ごとに変わる版。等幅だと「Gemini」の字間が空く）があれば使う"""
    from PIL import ImageFont
    p = Path(r"C:\Windows\Fonts\BIZ-UDGothicB.ttc")
    return ImageFont.truetype(str(p), size, index=1) if p.exists() else jp_font(size, bold=True)


def caption_png(scene, path):
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = cap_font(50)
    lines = scene["text"].split("\n")
    lh = 66
    y = H - 44 - lh * len(lines)
    for line in lines:
        tw = d.textlength(line, font=f)
        d.text(((W - tw) / 2, y), line, font=f, fill="white", stroke_width=5, stroke_fill="black")
        y += lh
    if scene.get("label"):  # 場面の補足（上部の帯）
        lf = cap_font(30)
        tw = d.textlength(scene["label"], font=lf)
        x0, y0 = (W - tw) / 2 - 24, 84
        d.rounded_rectangle((x0, y0, x0 + tw + 48, y0 + 54), 27, fill=(20, 40, 90, 225))
        d.text((x0 + 24, y0 + 9), scene["label"], font=lf, fill="white")
    im.save(path)


def still_map(path):
    m = Image.open(WORK / "map_p1.png").convert("RGB")
    bg = Image.new("RGB", (W, H), (60, 64, 72))
    mh = H - 60
    m = m.resize((m.width * mh // m.height, mh))
    bg.paste(m, ((W - m.width) // 2, 30))
    bg.save(path)


def title_card(path):
    im = Image.new("RGB", (W, H), (22, 52, 120))
    d = ImageDraw.Draw(im)
    for txt, size, y, col in (("おうち防災チェック", 120, 380, "white"),
                              ("間取り図と Gemini で、深夜の大地震に備える", 46, 560, (210, 225, 255))):
        f = cap_font(size)
        d.text(((W - d.textlength(txt, font=f)) / 2, y), txt, font=f, fill=col)
    im.save(path)


# ---------- 編集 ----------
def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(args):
    r = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])


ENC = ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS)]


def build_scene(scene, marks, rec, out):
    """録画の区間を切り出して速さを変え、足りなければ最後のコマを止めて伸ばし、字幕を重ねる"""
    cap = WORK / f"cap{scene['no']}.png"
    caption_png(scene, cap)
    dur = scene["dur"]
    if scene["segs"] == "ending":  # 防災マップ 2.5秒 → 定期点検 2.5秒 → タイトル 3秒
        still_map(WORK / "map_still.png")
        title_card(WORK / "title.png")
        a, b = marks["s8_insp_a"], marks["s8_insp_b"]
        inputs = ["-loop", "1", "-t", "2.5", "-i", str(WORK / "map_still.png"),
                  "-ss", str(a), "-t", str(b - a), "-i", str(rec),
                  "-loop", "1", "-t", "3", "-i", str(WORK / "title.png"),
                  "-loop", "1", "-i", str(cap)]
        fc = ("[0:v]fps=30,format=yuv420p,setsar=1[v0];"
              "[1:v]fps=30,setpts=PTS-STARTPTS,trim=duration=2.5,format=yuv420p,setsar=1[v1];"
              "[2:v]fps=30,format=yuv420p,setsar=1[v2];"
              "[v0][v1][v2]concat=n=3:v=1:a=0[base];"
              # タイトルの間は字幕を消す
              f"[base][3:v]overlay=0:0:enable='lt(t,5)':shortest=1,trim=duration={dur},fade=t=out:st={dur - 0.6}:d=0.6[v]")
        run([*inputs, "-filter_complex", fc, "-map", "[v]", *ENC, "-t", str(dur), str(out)])
        return dur
    inputs, parts, natural = [], [], 0.0
    for i, (ma, mb, speed) in enumerate(scene["segs"]):
        a, b = marks[ma], marks[mb] - 0.25  # 区切りの直後に次の操作をしているので、終わりは少し手前で切る
        inputs += ["-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(rec)]
        parts.append(f"[{i}:v]fps=30,setpts=(PTS-STARTPTS)/{speed},format=yuv420p,setsar=1[p{i}]")
        natural += (b - a) / speed
    n = len(scene["segs"])
    scale = max(1.0, natural / dur)  # 長すぎるときは全体を早送り
    concat = "".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[c]"
    fc = ";".join(parts) + ";" + concat + f";[c]setpts=PTS/{scale:.4f},tpad=stop_mode=clone:stop_duration={dur}," \
        f"trim=duration={dur}[base];[base][{n}:v]overlay=0:0[v]"
    if scene["no"] == 1:
        fc = fc.replace("[v]", ",fade=t=in:st=0:d=0.6[v]")
    run([*inputs, "-loop", "1", "-i", str(cap), "-filter_complex", fc, "-map", "[v]", *ENC, "-t", str(dur), str(out)])
    return min(natural / scale, dur)


def sync_offset(rec, sync_mark):
    """録画の中で画面が黒い区間の始まり（＝印 sync の 0.1 秒前）を探し、印の時刻 → 録画の時刻のずれを返す"""
    r = subprocess.run([ffmpeg(), "-hide_banner", "-t", "6", "-i", str(rec), "-vf", "blackdetect=d=0.2:pix_th=0.05",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    import re
    m = re.search(r"black_start:([\d.]+)", r.stderr)
    if not m:
        raise SystemExit("録画の中に時刻合わせの黒い画面が見つかりません")
    return float(m.group(1)) + 0.1 - sync_mark


def edit(marks):
    rec = WORK / "rec.webm"
    off = sync_offset(rec, marks["sync"])
    print(f"録画と印のずれ：{off:+.2f} 秒（補正する）")
    marks = {k: (v + off if isinstance(v, (int, float)) else v) for k, v in marks.items()}
    clips, rows, t = [], [], 0.0
    for s in SCENES:
        out = WORK / f"scene{s['no']}.mp4"
        used = build_scene(s, marks, rec, out)
        clips.append(out)
        rest = "・残りは最後のコマで止めて伸ばした" if used < s["dur"] - 0.05 else ""
        rows.append(f"{s['no']}. {t:5.1f}〜{t + s['dur']:5.1f} 秒（{s['dur']} 秒）{s['title']}"
                    f"（録画・静止画を使った長さ {used:.1f} 秒{rest}）")
        t += s["dur"]
    lst = WORK / "concat.txt"
    lst.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8")
    run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(OUT_MP4)])
    rows.append(f"合計 {t:.1f} 秒（1920×1080・30fps・音声なし。ナレーションの文は字幕）")
    OUT_LIST.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("\n".join(rows))


def main():
    if "--edit" in sys.argv:
        marks = json.loads((WORK / "marks.json").read_text(encoding="utf-8"))
    else:
        marks = record()
    edit(marks)
    print(f"保存: {OUT_MP4.name}, {OUT_LIST.name}")


if __name__ == "__main__":
    main()
