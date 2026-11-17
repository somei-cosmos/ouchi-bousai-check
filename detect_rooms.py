"""
間取り図から部屋・設備・出入口の位置を Gemini に座標で返させ、画像に重ねて確認する実験

使い方:
  python detect_rooms.py other.png       # 画像を読み、other_rooms.json / other_rooms.png を出力
  （sample_1k.png・house_1f.png・house_2f.png は、同じ名前の _rooms.json が描いたときの正解なので、この実験では使わない）
  2回目以降は保存済みの JSON を使い、Gemini は呼ばない（呼び直すときは --refresh）
  再試行・モデルのフォールバックは gemini_util.py を参照
"""

import argparse
import json
import mimetypes
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PROMPT = """\
この画像は日本の賃貸物件の間取り図です。
図面に描かれている部屋・設備・出入口をすべて検出し、それぞれの位置をバウンディングボックスで返してください。

検出対象の例:
- 部屋 (type: "room"): 玄関、K、LDK、洋室、和室、UB・浴室、洗面所、トイレ、CL・WIC・納戸・収納、ホール・廊下、階段、バルコニー など
  （階段も1つの部屋として返す。一軒家の図面では、階ごとに別の画像になっている）
- 設備 (type: "fixture"): 靴箱、冷蔵庫置場、洗濯機置場、コンロ、シンク、洗面台、便器 など
- ドア (type: "door"): 玄関ドア、各部屋のドア、引き戸、折れ戸 など（ドアごとに1件）
- 窓 (type: "window"): 掃き出し窓、腰窓 など（窓ごとに1件）

出力は次の形式の JSON オブジェクトのみ:
{
  "items": [
    {"label": "名前", "type": "room" | "fixture" | "door" | "window", "box_2d": [ymin, xmin, ymax, xmax]}
  ],
  "connections": [
    {"from": "部屋名", "to": "部屋名", "via": "door" | "opening" | "window", "door_label": "ドア・窓の名前 または null"}
  ]
}

- box_2d は画像全体を 0〜1000 に正規化した整数座標
- label は図面の表記に合わせる（例: "洋室7.5帖"）。同じ種類が複数あれば「ドア(洋室)」のように区別する
- 図面に描かれていないものは出力しない

部屋どうしのつながり (connections) についての注意:
- 人が直接行き来できる、隣り合った部屋の組み合わせを1組につき1件返す。from / to は items の部屋の label と同じ表記にする
- via は、ドアや引き戸・折れ戸を通るなら "door"、掃き出し窓を通るなら "window"、
  壁も建具もなく床がひと続きになっている境界（例: 玄関と K、LDK の中の区切り）なら "opening"
- door_label には、通るドア・窓の items での label を入れる。"opening" のときは null
- 壁で仕切られていて建具がない部屋どうし（例: CL とトイレ）は出力しない
- 外への出入口（玄関ドアの外側など）は出力しない
- 階段とホール・廊下のように、壁なしで接している所も "opening" として返す

区画の範囲についての注意:
- 部屋の範囲は、壁と他の区画に囲まれた床の範囲とする。
  K や廊下のような通路状の区画も、壁と隣の区画の境界までとし、ドアの開閉の弧が隣の部屋に入り込んでいても、その弧は含めない
- シンク、コンロ、洗面台、便器、浴槽、洗濯機置場、冷蔵庫置場などの設備は、まとめずに1つずつ個別に返す
"""

TYPE_COLORS = {
    "room": (220, 40, 40),      # 赤
    "fixture": (30, 110, 230),  # 青
    "door": (20, 160, 60),      # 緑
    "window": (230, 140, 0),    # オレンジ
}
DEFAULT_COLOR = (150, 0, 150)

# 日本語フォントは同梱しない（再配布できないため）。環境変数 JP_FONT で指定するか、OS にあるものを探す
FONT_CANDIDATES = [p for p in [os.environ.get("JP_FONT")] if p] + [
    r"C:\Windows\Fonts\meiryo.ttc",
    r"C:\Windows\Fonts\YuGothM.ttc",
    r"C:\Windows\Fonts\msgothic.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",       # Linux（fonts-noto-cjk）
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",               # macOS
]

SCALE = 2  # 元画像が小さいので拡大してから描画する


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    sys.exit("日本語フォントが見つかりません: " + ", ".join(FONT_CANDIDATES))


def detect(image_path: Path, models: list[str] | None) -> tuple[list[dict], list[dict]]:
    """(区画の配列, 部屋のつながりの配列) を返す"""
    from google.genai import types

    from gemini_util import generate

    mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
    response, used = generate(
        [types.Part.from_bytes(data=image_path.read_bytes(), mime_type=mime), PROMPT],
        models=models,
        response_mime_type="application/json",
    )
    print(f"使用モデル: {used}")
    data = json.loads(response.text)
    if isinstance(data, list):  # 区画の配列だけが返ってきた場合
        return data, []
    items = data.get("items") or next((v for v in data.values() if isinstance(v, list)), [])
    return items, clean_connections(items, data.get("connections") or [])


def clean_connections(items: list[dict], connections: list[dict]) -> list[dict]:
    """部屋名が items にないもの・形式がおかしいものを除く"""
    rooms = {it["label"] for it in items if it.get("type") == "room"}
    openings = {it["label"] for it in items if it.get("type") in ("door", "window")}
    out = []
    for c in connections:
        if not isinstance(c, dict) or c.get("from") not in rooms or c.get("to") not in rooms or c["from"] == c["to"]:
            continue
        via = c.get("via") if c.get("via") in ("door", "opening", "window") else "door"
        label = c.get("door_label") if c.get("door_label") in openings and via != "opening" else None
        out.append({"from": c["from"], "to": c["to"], "via": via, "door_label": label})
    return out


def draw(image_path: Path, items: list[dict], out_path: Path) -> None:
    img = Image.open(image_path).convert("RGB")
    img = img.resize((img.width * SCALE, img.height * SCALE), Image.LANCZOS)
    w, h = img.size
    draw_ = ImageDraw.Draw(img)
    font = load_font(14)

    for i, item in enumerate(items):
        box = item.get("box_2d")
        if not box or len(box) != 4:
            print(f"[skip] box_2d が不正: {item}")
            continue
        ymin, xmin, ymax, xmax = box
        x0, y0 = xmin / 1000 * w, ymin / 1000 * h
        x1, y1 = xmax / 1000 * w, ymax / 1000 * h
        color = TYPE_COLORS.get(item.get("type"), DEFAULT_COLOR)
        draw_.rectangle([x0, y0, x1, y1], outline=color, width=2)

        text = f"{i}:{item.get('label', '?')}"
        tb = draw_.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx = min(max(x0, 0), w - tw - 4)
        ty = y0 - th - 4 if y0 - th - 4 >= 0 else y0 + 2
        draw_.rectangle([tx, ty, tx + tw + 4, ty + th + 4], fill=color)
        draw_.text((tx + 2, ty + 2 - tb[1]), text, fill="white", font=font)

    # 凡例
    lx, ly = 6, 6
    for t, c in TYPE_COLORS.items():
        draw_.rectangle([lx, ly, lx + 12, ly + 12], fill=c)
        draw_.text((lx + 16, ly - 2), t, fill=c, font=font)
        ly += 18

    img.save(out_path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", help="間取り図の画像ファイル")
    parser.add_argument("--model", help="モデルを1つに固定する（省略時は 3.8 → 3.7 → 3.6 → 3.5-flash の順にフォールバック）")
    parser.add_argument("--refresh", action="store_true", help="キャッシュ済み JSON があっても Gemini を呼び直す")
    args = parser.parse_args()

    image_path = Path(args.image)
    if image_path.stem in ("sample_1k", "house_1f", "house_2f"):
        raise SystemExit(f"{image_path.name} の {image_path.stem}_rooms.json は正解の区画です。上書きしないよう、画像をコピーして別の名前で試してください")
    json_path = image_path.with_name(image_path.stem + "_rooms.json")
    conn_path = image_path.with_name(image_path.stem + "_connections.json")
    out_path = image_path.with_name(image_path.stem + "_rooms.png")

    if json_path.exists() and not args.refresh:
        print(f"キャッシュを使用: {json_path}（Gemini を呼び直すには --refresh）")
        items = json.loads(json_path.read_text(encoding="utf-8"))
    else:
        items, connections = detect(image_path, [args.model] if args.model else None)
        json_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        conn_path.write_text(json.dumps(connections, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"保存: {json_path}（{len(items)} 件） / {conn_path}（{len(connections)} 件）")

    for i, item in enumerate(items):
        print(f"{i:2d} {item.get('type', '?'):8s} {item.get('label', '?')}  {item.get('box_2d')}")

    if conn_path.exists():
        for c in json.loads(conn_path.read_text(encoding="utf-8")):
            print(f"   つながり: {c['from']} ⇄ {c['to']}  {c['via']}  {c.get('door_label')}")

    draw(image_path, items, out_path)
    print(f"保存: {out_path}")


if __name__ == "__main__":
    main()
