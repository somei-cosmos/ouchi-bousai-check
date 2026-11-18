"""
Gemini 呼び出しの共通処理（再試行・モデルのフォールバック・thinking 設定）

- SDK 側で指数バックオフの再試行（429/500/503/504）
- それでも失敗したら gemini-3.8-flash → 3.7-flash → 3.6-flash → 3.5-flash の順に切り替え
  （2.5-flash は新しい利用者には 404 になるため外した）
- thinking_level="low" が拒否されたら thinking_budget=1024、それも駄目なら thinking 設定なし
  （2.5 系は thinking_budget=1024 から）
- 全部失敗したら AllModelsFailed を投げる
"""

import os
import sys
import time

from google import genai
from google.genai import errors, types

FALLBACK_MODELS = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash"]

HTTP_OPTIONS = types.HttpOptions(
    timeout=300_000,  # ミリ秒
    retry_options=types.HttpRetryOptions(
        attempts=4,
        initial_delay=2.0,
        max_delay=60.0,
        exp_base=2.0,
        # 504（サーバー側の処理時間切れ）は同じモデルで再試行しても通りにくく、待ち時間が何倍にも
        # なるだけなので対象外にし、すぐ次のモデルへ切り替える
        http_status_codes=[429, 500, 503],
    ),
)

THINKING_VARIANTS = [
    ("thinking_level=low", types.ThinkingConfig(thinking_level="low")),
    ("thinking_budget=1024", types.ThinkingConfig(thinking_budget=1024)),
    ("thinking なし", None),
]
# 2.5 系は thinking_level に対応していないので thinking_budget から
THINKING_VARIANTS_25 = THINKING_VARIANTS[1:]


class AllModelsFailed(RuntimeError):
    pass


_last_model = None


def last_model():
    """直前に成功したモデル名"""
    return _last_model


def make_client() -> genai.Client:
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("環境変数 GEMINI_API_KEY が設定されていません。")
    return genai.Client(http_options=HTTP_OPTIONS)


def log(msg: str) -> None:
    print(f"[gemini] {msg}", file=sys.stderr, flush=True)


def generate(contents, models=None, thinking="low", **config_kwargs):
    """フォールバック付きで generate_content を呼び、(response, 使ったモデル名) を返す。

    thinking="minimal" にすると、まず thinking_level=minimal で試す（拒否されたら low 以降へ）
    """
    client = make_client()
    models = models or FALLBACK_MODELS
    last_error = None
    first = [] if thinking == "low" else [(f"thinking_level={thinking}", types.ThinkingConfig(thinking_level=thinking))]

    for model in models:
        variants = THINKING_VARIANTS_25 if model.startswith("gemini-2.5") else first + THINKING_VARIANTS
        for label, tc in variants:
            config = types.GenerateContentConfig(thinking_config=tc, **config_kwargs)
            start = time.time()
            try:
                log(f"{model}（{label}）で呼び出し中…")
                response = client.models.generate_content(model=model, contents=contents, config=config)
                log(f"{model}（{label}）成功 {time.time() - start:.0f}秒")
                global _last_model
                _last_model = model
                return response, model
            except errors.ClientError as e:
                last_error = e
                if e.code == 400 and tc is not None:
                    log(f"{model}: {label} が拒否されました（{e.message}）→ 設定を変えて再試行")
                    continue  # 次の thinking 設定で同じモデルを試す
                if e.code in (404, 429):
                    log(f"{model}: {e.code} {e.message} → 次のモデルへ")
                    break
                raise
            except Exception as e:  # 503 の再試行切れ・タイムアウトなど
                last_error = e
                log(f"{model}: {type(e).__name__}: {str(e)[:200]} → 次のモデルへ")
                break

    raise AllModelsFailed(f"すべてのモデルで失敗しました: {last_error}")
