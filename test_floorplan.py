"""
間取り図 × 家具・備蓄配置 → Gemini で防災チェックを試すスクリプト

使い方:
  1. pip install google-genai
  2. 環境変数 GEMINI_API_KEY に AI Studio で発行したキーを設定
  3. python test_floorplan.py 間取り図.png
     （家具配置を変えたいときは layout.txt を作って --layout layout.txt）
     （モデルを変えたいときは --model モデル名。--list-models で一覧表示）
"""

import argparse
import mimetypes
import os
import sys
from pathlib import Path

from google import genai
from google.genai import types

DEFAULT_LAYOUT = """\
- 寝室：ベッド（北側の壁沿い）、背の高い本棚（ベッドの横）
- リビング：テレビ台、食器棚
- 玄関横の収納：水と非常食
- 懐中電灯：リビングの引き出し
"""

PROMPT_TEMPLATE = """\
この間取り図は私の家です。家具と備蓄品は次のように置いています。
{layout}
「深夜2時に震度6強の地震が起き、停電した」という場面を想定して、
寝室にいる人の視点で、次の点を間取り上の位置関係から具体的に指摘してください。
1. 家具の転倒で危険な場所や、避難経路をふさぐもの
2. 備蓄品や懐中電灯にたどり着けるか
3. 改善すべきことを優先度順に3つ

最後に、間取り図から読み取れた部屋の構成（部屋名と位置関係）も簡潔に書いてください。
読み取れなかった部分は推測せず「不明」と書いてください。
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", nargs="?", help="間取り図の画像ファイル")
    parser.add_argument("--layout", help="家具・備蓄の配置を書いたテキストファイル")
    parser.add_argument("--model", default="gemini-flash-latest", help="使用するモデル名")
    parser.add_argument("--list-models", action="store_true", help="使えるモデルを一覧表示")
    args = parser.parse_args()

    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("環境変数 GEMINI_API_KEY が設定されていません。")

    client = genai.Client()  # GEMINI_API_KEY を自動で読む

    if args.list_models:
        for m in client.models.list():
            print(m.name)
        return

    if not args.image:
        sys.exit("間取り図の画像ファイルを指定してください。")

    image_path = Path(args.image)
    mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
    layout = Path(args.layout).read_text(encoding="utf-8") if args.layout else DEFAULT_LAYOUT

    response = client.models.generate_content(
        model=args.model,
        contents=[
            types.Part.from_bytes(data=image_path.read_bytes(), mime_type=mime),
            PROMPT_TEMPLATE.format(layout=layout),
        ],
    )
    print(response.text)


if __name__ == "__main__":
    main()
