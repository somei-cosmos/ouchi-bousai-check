"""
写真が届くまでの確認用に、家具と転倒防止策の「仮の画像」を描く（実写ではない）

  python make_test_photos.py  → test_photos/fridge_belt.png, bookshelf_pole.png, cupboard_none.png
"""

from pathlib import Path

from PIL import Image, ImageDraw

from detect_rooms import load_font

OUT = Path(__file__).parent / "test_photos"
INK = (60, 60, 60)


def base(title):
    im = Image.new("RGB", (640, 800), (236, 232, 224))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 640, 70], fill=(250, 250, 250))          # 天井
    d.line([(0, 70), (640, 70)], fill=(180, 180, 180), width=3)
    d.rectangle([0, 700, 640, 800], fill=(196, 160, 118))       # 床
    d.rectangle([0, 760, 640, 800], fill=(40, 40, 40))
    d.text((14, 768), f"テスト用の仮画像（実写ではありません）：{title}", fill="white", font=load_font(18))
    return im, d


def fridge_belt():
    im, d = base("冷蔵庫とベルト")
    d.rounded_rectangle([170, 150, 470, 700], radius=18, fill=(245, 245, 245), outline=INK, width=4)
    d.line([(170, 360), (470, 360)], fill=INK, width=3)
    d.rectangle([440, 200, 452, 320], fill=INK)
    d.rectangle([440, 400, 452, 560], fill=INK)
    for x in (220, 400):   # 冷蔵庫の上から壁へ張ったベルト
        d.line([(x, 150), (x, 100)], fill=(30, 80, 160), width=12)
        d.rectangle([x - 20, 88, x + 20, 104], fill=(120, 120, 120))  # 壁側の金具
    d.text((480, 92), "← ベルト", fill=(30, 80, 160), font=load_font(22))
    return im


def bookshelf_pole():
    im, d = base("本棚と突っ張り棒")
    d.rectangle([150, 180, 490, 700], fill=(170, 120, 72), outline=INK, width=4)
    for y in (300, 420, 540):
        d.rectangle([162, y, 478, y + 12], fill=(120, 80, 45))
    for i, x in enumerate(range(175, 460, 26)):
        h = 70 + (i * 7) % 30
        d.rectangle([x, 290 - h, x + 18, 290], fill=[(200, 60, 60), (60, 120, 200), (60, 160, 90)][i % 3])
    for x, gap in ((200, 0), (440, 10)):  # 突っ張り棒（右側は天井から少し浮いている）
        d.rectangle([x - 8, 75 + gap, x + 8, 180], fill=(210, 210, 210), outline=INK, width=2)
        d.rectangle([x - 26, 70 + gap, x + 26, 78 + gap], fill=(150, 150, 150))
    d.text((470, 110), "← すき間", fill=(200, 40, 40), font=load_font(22))
    return im


def cupboard_none():
    im, d = base("食器棚（対策なし）")
    d.rectangle([140, 140, 500, 700], fill=(222, 206, 180), outline=INK, width=4)
    d.line([(140, 420), (500, 420)], fill=INK, width=4)
    for x0 in (150, 325):
        d.rectangle([x0, 150, x0 + 165, 410], fill=(205, 225, 235), outline=INK, width=2)
    return im


def stock_water():
    im, d = base("保存水 2L ×6本")
    for i in range(6):
        x = 90 + (i % 3) * 160
        y = 240 + (i // 3) * 230
        d.rounded_rectangle([x, y, x + 120, y + 210], radius=16, fill=(200, 228, 245), outline=INK, width=3)
        d.rectangle([x + 40, y - 22, x + 80, y], fill=(80, 120, 200))
        d.rectangle([x + 10, y + 70, x + 110, y + 120], fill="white")
        d.text((x + 18, y + 80), "保存水 2L", fill=INK, font=load_font(18))
    d.text((90, 180), "賞味期限 2031.03", fill=(160, 30, 30), font=load_font(24))
    return im


def stock_food():
    im, d = base("非常食")
    f = load_font(18)
    for i in range(6):
        x = 70 + (i % 3) * 120
        d.rectangle([x, 150 + (i // 3) * 140, x + 100, 270 + (i // 3) * 140], fill=(250, 240, 210), outline=INK, width=2)
        d.text((x + 8, 190 + (i // 3) * 140), "アルファ米", fill=INK, font=f)
    for i in range(3):
        cx = 140 + i * 130
        d.ellipse([cx - 50, 470, cx + 50, 510], fill=(200, 200, 200), outline=INK, width=2)
        d.rectangle([cx - 50, 490, cx + 50, 600], fill=(230, 180, 80), outline=INK, width=2)
        d.text((cx - 36, 530), "缶パン", fill=INK, font=f)
    for i in range(4):
        x = 440 + (i % 2) * 90
        d.rectangle([x, 150 + (i // 2) * 120, x + 80, 250 + (i // 2) * 120], fill=(220, 120, 60), outline=INK, width=2)
        d.text((x + 6, 185 + (i // 2) * 120), "カレー", fill="white", font=f)
    d.text((60, 640), "期限 2030.8 / 2026.12.05 / 2026.10", fill=(160, 30, 30), font=load_font(22))
    return im


def extinguisher_label():
    im, d = base("消火器のラベル")
    d.rounded_rectangle([230, 170, 410, 700], radius=40, fill=(200, 40, 40), outline=INK, width=4)
    d.rectangle([280, 120, 360, 172], fill=(60, 60, 60))
    d.rectangle([250, 330, 390, 520], fill=(250, 250, 240))
    for i, t in enumerate(["住宅用消火器", "2017年製", "使用期限", "2027年6月"]):
        d.text((262, 345 + i * 42), t, fill=INK, font=load_font(22))
    return im


def alarm_label():
    im, d = base("火災警報器の裏のラベル")
    d.ellipse([170, 200, 470, 500], fill=(248, 248, 248), outline=INK, width=4)
    d.rectangle([230, 300, 410, 400], fill=(255, 255, 230))
    for i, t in enumerate(["住宅用火災警報器", "煙式", "2015年製"]):
        d.text((242, 308 + i * 30), t, fill=INK, font=load_font(20))
    return im


def bag():
    im, d = base("非常持ち出し袋の中身")
    d.rectangle([60, 520, 580, 700], fill=(230, 120, 40), outline=INK, width=4)  # 袋
    for i, x in enumerate((90, 150, 210)):
        d.rectangle([x, 300, x + 40, 480], fill=(190, 220, 250), outline=INK, width=3)  # 水 500mL
    for x in (300, 380):
        d.ellipse([x, 380, x + 70, 450], fill=(210, 180, 120), outline=INK, width=3)    # 乾パン
    d.rectangle([470, 380, 560, 460], fill=(80, 80, 80))                               # ラジオ
    return im


def main():
    OUT.mkdir(exist_ok=True)
    for name, fn in (("fridge_belt", fridge_belt), ("bookshelf_pole", bookshelf_pole), ("cupboard_none", cupboard_none),
                     ("stock_water", stock_water), ("stock_food", stock_food),
                     ("extinguisher_label", extinguisher_label), ("alarm_label", alarm_label), ("bag", bag)):
        fn().save(OUT / f"{name}.png")
        print(f"保存: test_photos/{name}.png")


if __name__ == "__main__":
    main()
