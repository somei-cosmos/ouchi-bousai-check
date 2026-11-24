"""
judge.py の判定結果（judge_result.json）を Gemini に渡し、防災の改善策を文章で生成する

使い方:
  python advise.py                  # judge_result.json の「賃貸」設定に従う
  python advise.py --rental         # 賃貸として助言（壁に穴を開けられない・間取りは変えられない）
  python advise.py --owned          # 持ち家として助言
  出力は advice_rental.md / advice_owned.md にも保存
"""

import argparse
import json
from pathlib import Path

from gemini_util import generate

PROMPT = """\
あなたは住まいの地震対策のアドバイザーです。
以下は、ある住まいの間取りと家具配置を、プログラムで幾何計算して判定した結果（JSON）です。
深夜に大地震が起き、停電した場面を想定しています。寝る位置（ベッド）から行動を始めます。

# 住まいの条件
{housing}

# 判定結果（距離の単位は m。「未登録」はその設備を図面に置いていないこと）
```json
{result}
```

# 判定項目の意味
- a: 倒れた家具が寝る位置（ベッド）にかかるか。頭側にかかるかも判定している
- b: 倒れた家具がドアにかかるか
- c: 寝る位置から玄関まで、倒れた家具を避けて行けるか
- d: 玄関に行けない場合、バルコニーへ逃げられるか
- e: 懐中電灯・備蓄品に手が届くか、その距離
- 家具ごとの「転倒防止策」: 写真で確認した対策。「固定済み」の家具は判定では倒れない想定、「一部対策済み」は倒れる範囲を半分として計算済み。
  すでに対策済みの家具には、同じ対策を勧め直さず、点検（ゆるみ・外れ）を促す。
  対策済みの家具を「絶対に安全」「倒れない」と書かない。揺れの大きさや取り付けの状態によっては倒れることがある、と添える
- f: （複数階の家のみ）階段が使えない場合に、寝る階のバルコニーへ逃げられるか。階段に倒れてくる家具
- 家の場所のハザード（ある場合）: 公的な想定（重ねるハザードマップ・J-SHIS）から取った、その場所の揺れの確率・地盤・浸水深・
  浸水継続時間・土砂災害警戒区域など。浸水の想定がある場合は、備蓄を2階や高い棚に置くなど置き場所の助言に反映し、
  浸水が長く続く想定なら、その日数分の備蓄を勧める。「想定区域外」は安全という意味ではないので、安全と書かない。
  ハザードに触れたときは、文の最後に「最新・詳細はお住まいの市町村のハザードマップで確認してください」と添え、出典を1行書く
- 備蓄の日数（ある場合）: 目安の日数（浸水が長く続く想定の場所では、その日数）と、備蓄全体の日数、
  倒れた家具で取りに行けない分を除いた「地震後に使える」日数。助言では「目安は N 日分。地震後に使えるのは水 M 日分・食料 K 日分」
  のように、この数字をそのまま使って具体的に書く。目安の根拠（浸水継続時間の想定）も一言添える
- 部屋の階（ある場合）: 1階建ての家・マンションの部屋が何階にあるか。浸水の想定深と合わせて、部屋が浸水するか、
  孤立のおそれ（上の階で浸水は届かないが、出入口が水につかる）かを判断して書く
- g_火災への備え（ある場合）: 地震後の火災に備える設備。
  消火器: 火元（コンロ）から歩く距離と評価、地震後に寝る位置・火元から取りに行けるか、ラベルから読んだ使用期限と期限の状態。
  火元からの距離の目安（近い／遠い／ほどよい）は出典のある基準ではなく、このアプリの目安。
  メートル数で「近すぎる」「遠すぎる」と断定せず、「コンロのすぐ横だと、火が出たときに取りにくいことがあります」のように、目安と分かる表現にする。
  期限が「不明」のときは期限を推測せず、ラベルの使用期限を確認するよう書く。
  住宅用火災警報器: 設置が必要な場所（寝る部屋、寝る部屋が2階以上のときの階段）と未設置の場所、製造からの年数（交換の目安は10年）。
  未設置の場所があれば必ず指摘する。設置の義務や交換の目安を書くときは断定しすぎず
  （「一般に」「目安として」）、「設置が必要な場所は市町村の火災予防条例で異なるので、詳しくは市町村の消防の案内を確認してください」と添える。
  分電盤: 寝る位置から玄関へ行く途中でどれだけ寄り道すれば届くか、地震後に届くか。家を離れるときにブレーカーを落とす（通電火災の防止）助言に使う。
  ガスの元栓・水道の元栓: 場所だけ（判定はしていない）
- h_持ち出し袋・靴（ある場合）: 非常持ち出し袋が玄関の近く（玄関から3m以内を目安）か、地震後に取りに行けるか。
  靴・スリッパが寝る位置から手が届くか（0.6m以内）。割れたガラスでのけがを防ぐため、枕元に靴を置く助言に使う
- 部屋名の「1F:」「2F:」は階を表す。経路は階段を通って階をまたいで計算している

# 書いてほしいこと
1. まず「いちばん危ないこと」を1〜2文で。
2. 改善策を最大5つ。並べる順番は次のとおり（同じ段の中では危険の大きい順）:
   ① 地震で命に関わること：寝る位置に倒れてくる家具、玄関・バルコニーへの逃げ道をふさぐ家具、
      逃げるときのけがや移動に関わる物（枕元の靴・スリッパ、懐中電灯などの明かり）
   ② 地震後の備え：備蓄（量・置き場所・取りに行けるか）、火災への備え
   ③ 浸水・土砂災害など、地震以外のハザードへの備え
   当てはまる危険がない段は飛ばす（「問題ありません」の項目を立てない）。
   それぞれの改善策は、次の3つの観点で考える:
   - 動かす: 配置を変えて危険そのものをなくす（どこへ動かすかを、判定結果の部屋・倒れる向き・部屋のつながりに基づいて具体的に）
   - 固定する: 動かせない場合の転倒防止策（{fix_hint}）
   - 代わりの手を打つ: 固定もできない・不十分な場合の対策（枕元に置く物、備蓄の分散など）
   当てはまる観点だけを箇条書きにする。当てはまらない観点は、見出しも「—」も書かずに省く。
3. g・h がある場合は、最後に「火災への備え」として、消火器・警報器・分電盤・持ち出し袋の見直し点を短い箇条書きで（問題がなければ1行）。
   ただし、火災への備えで命に関わる大きな問題（寝る部屋に火災警報器がない など）は、2. の②に入れてよい。

# 守ること
- 判定結果に書かれていない事実（家具の中身、建物の構造、住人の人数など）を決めつけない。必要なら「〜の場合は」と条件をつける。
- 判定はプログラムによる簡易計算で、家具は正面に高さ分だけ倒れると仮定している。この前提に触れつつ、断定しすぎない。
- 判定項目の記号（a〜h）や JSON のキー名（「e_備蓄品・懐中電灯」「c_玄関への避難経路」など）は本文に書かない。
  「改善項目：e」のような添え書きもしない。読む人には「逃げ道」「備蓄」のような普通の言葉で伝える。
- 「未登録」は「図面に置いていない」という意味で、持っていないとは限らない。持っていないと断定せず、
  「登録されていなければ、ベッドの近くに置くことを勧めます」のように書く。
- 日本語で、マークダウンの見出しと箇条書きを使い、全体で800字程度に収める。
"""

RENTAL = (
    "賃貸住宅。壁に穴を開けられない（ネジ・L字金具は不可）、間取りは変えられない。",
    "壁に穴を開けない方法に限る。突っ張り棒、粘着式の耐震マット・ストッパー、家具の連結、"
    "ガラス飛散防止フィルムなど",
)
OWNED = (
    "持ち家。壁の下地へのネジ止めや L字金具の取り付けができる。リフォームも選択肢になりうる。",
    "L字金具やベルトで壁の下地（柱・間柱）に固定する方法を優先し、突っ張り棒や耐震マットは補助として",
)


FALLBACK_NOTICE = "AI の助言を取得できなかったため、基本の判定のみ表示しています"


def basic_advice(result: dict, rental: bool) -> str:
    """Gemini が使えないときの最小限の定型文（判定結果をそのまま言葉にするだけ）"""
    lines = ["## 基本の判定", ""]
    fix = "突っ張り棒や耐震マットで転倒を防いでください" if rental else "L字金具などで壁に固定してください"
    for f in result["家具ごとの判定"]:
        if f["a_寝る位置にかかる"]:
            where = "頭側" if f["a_頭側にかかる"] else "ベッド"
            lines.append(f"- {f['家具']}が倒れると{where}にかかります。寝る位置から離すか、{fix}。")
        if f["b_ふさぐドア"]:
            lines.append(f"- {f['家具']}が倒れると{'・'.join(f['b_ふさぐドア'])}をふさぎます。置き場所を見直すか、{fix}。")
    c = result["c_玄関への避難経路"]
    if not c["地震後に到達できる"]:
        lines.append(f"- 玄関までの避難経路がふさがれます（原因: {'・'.join(c.get('ふさいでいる家具', []))}）。")
        d = result.get("d_バルコニーへの避難経路")
        if d is None:
            lines.append("  - 玄関のほかに逃げ道がありません。最優先で配置を見直してください。")
        else:
            lines.append("  - バルコニーへは逃げられます。" if d["地震後に到達できる"] else "  - バルコニーへも行けません。最優先で配置を見直してください。")
    f = result.get("f_階段が使えない場合")
    if f:
        if f.get("階段に倒れてくる家具"):
            lines.append(f"- {'・'.join(f['階段に倒れてくる家具'])}が倒れると階段をふさぎます。階段の近くに背の高い家具を置かないでください。")
        if not f.get("階段を使わずにバルコニーへ逃げられる"):
            lines.append("- 階段が使えないと、寝ている階に逃げ場がありません。避難はしごの用意や、寝る部屋の見直しを検討してください。")
    st = result.get("備蓄の日数") or {}
    if st.get("目安_日"):
        lines.append(f"- 備蓄の目安は {st['目安_日']}日分です（{st.get('目安の根拠', '')}）。"
                     f"地震後に使えるのは水 {st.get('地震後に使える水_日', '?')}日分・食料 {st.get('地震後に使える食料_日', '?')}日分です。")
    hz = result.get("家の場所のハザード") or {}
    flood = hz.get("洪水（想定最大規模）の浸水深")
    if flood and "区域外" not in flood and "できない" not in flood:
        lines.append(f"- この場所は洪水で {flood} の浸水が想定されています。備蓄は2階や高い棚にも分けて置いてください。")
    dur = hz.get("浸水継続時間（想定最大規模）")
    if dur and "区域外" not in dur and "できない" not in dur:
        lines.append(f"- 浸水が「{dur}」続く想定です。その日数分の備蓄を目安にしてください。")
    if hz:
        lines.append(f"- {hz.get('注意', '')}（{hz.get('出典', '')}）")
    for it in result["e_備蓄品・懐中電灯"]:
        if it["下敷きになる"]:
            lines.append(f"- {it['名前']}が{'・'.join(it['下敷きになる'])}の下敷きになります。")
        elif not it["地震後に到達できる"]:
            lines.append(f"- {it['名前']}に手が届きません。寝る位置の近くにも分けて置いてください。")
    g = result.get("g_火災への備え")
    if g:
        if not g["消火器"]:
            lines.append("- 消火器が登録されていません。台所の近く（火元から少し離れた、取りに行きやすい所）に置くと安心です。")
        for e in g["消火器"]:
            if not e["地震後に寝る位置から取りに行ける"]:
                lines.append(f"- {e['名前']}は地震後に取りに行けない位置です。置き場所を見直してください。")
            if e.get("火元からの距離の目安") in ("近い", "遠い"):
                lines.append(f"- {e['名前']}：{e['火元からの距離の評価']}。")
            if e["期限の状態"] != "期限内":
                lines.append(f"- {e['名前']}：{e['期限の状態']}。")
        a = g["住宅用火災警報器"]
        for room in a["未設置の場所"]:
            lines.append(f"- 住宅用火災警報器が {room} にありません。")
        for al in a["警報器"]:
            if "過ぎ" in al["交換の目安"] or "不明" in al["交換の目安"]:
                lines.append(f"- {al['名前']}（{al['部屋']}）：{al['交換の目安']}。")
        if a["未設置の場所"] or a["警報器"]:
            lines.append(f"  - {a['注意']}。")
        for b in g["分電盤"]:
            lines.append(f"- 家を離れるときは、{b['部屋']}の分電盤でブレーカーを落としてください（通電火災の防止）。"
                         + ("" if b["地震後に届く"] else "地震後は分電盤に届かないおそれがあります。"))
    h = result.get("h_持ち出し袋・靴") or {}
    for b in h.get("非常持ち出し袋", []):
        if not b["玄関の近く"]:
            lines.append(f"- {b['名前']}は玄関から離れています。玄関の近くに置くと持ち出しやすくなります。")
    for sh in h.get("靴・スリッパ", []):
        if not sh["手が届く"]:
            lines.append(f"- {sh['名前']}は寝る位置から手が届きません。枕元に置いてください。")
    if len(lines) == 2:
        lines.append("- 今回の配置では、大きな危険は見つかりませんでした。")
    return "\n".join(lines)


# 助言に使わない項目（描画・計算用の座標や設定、プロンプトに同じ説明があるもの）
DROP_KEYS = {"グリッド_m", "通行に必要な障害物からの距離_m", "縮尺", "倒れる範囲", "賃貸",
             "範囲_m", "設置範囲_m", "倒れる範囲_m", "位置_m", "火元からの距離の評価"}
# 空でも「置いていない」ことが助言に要る項目
KEEP_EMPTY = {"分電盤", "ガスの元栓", "水道の元栓", "非常持ち出し袋", "靴・スリッパ", "警報器", "未設置の場所"}


def slim(obj, key=None):
    """Gemini に送る判定結果を短くする（保存済みの助言の鍵は、削る前の結果から作るので変わらない）"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in DROP_KEYS or (k == "注意" and key in ("家の場所のハザード", "住宅用火災警報器")):
                continue  # 注意書きはプロンプトで同じことを指示している
            v = slim(v, k)
            if v in (None, [], {}, "") or (k.endswith("面積_m2") and not v):
                if k in KEEP_EMPTY:
                    out[k] = "未登録" if k != "未設置の場所" else []
                continue
            out[k] = v
        return out
    if isinstance(obj, list):
        return [slim(v, key) for v in obj]
    return obj


def build_prompt(result: dict, rental: bool) -> str:
    housing, fix_hint = RENTAL if rental else OWNED
    return PROMPT.format(housing=housing, fix_hint=fix_hint,
                         result=json.dumps(slim(result), ensure_ascii=False, separators=(",", ":")))


def make_advice(result: dict, rental: bool) -> dict:
    """助言を生成する。Gemini が全滅したら定型文を返す。"""
    from gemini_util import AllModelsFailed

    prompt = build_prompt(result, rental)
    try:
        response, used = generate(prompt, thinking="minimal")  # 文章を書くだけなので考える量は最小に
        return {"source": "gemini", "model": used, "notice": None, "text": response.text}
    except AllModelsFailed as e:
        return {"source": "fallback", "model": None, "notice": FALLBACK_NOTICE,
                "error": str(e), "text": basic_advice(result, rental)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("result", nargs="?", default="judge_result.json")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--rental", action="store_true", help="賃貸として助言する")
    group.add_argument("--owned", action="store_true", help="持ち家として助言する")
    args = parser.parse_args()

    result = json.loads(Path(args.result).read_text(encoding="utf-8"))
    rental = True if args.rental else False if args.owned else result["前提"].get("賃貸", True)

    advice = make_advice(result, rental)
    out = Path(args.result).with_name(f"advice_{'rental' if rental else 'owned'}.md")
    header = f"<!-- source: {advice['source']} model: {advice['model']} -->\n"
    if advice["notice"]:
        header += f"> {advice['notice']}\n\n"
    out.write_text(header + advice["text"] + "\n", encoding="utf-8")
    if advice["notice"]:
        print(f"※ {advice['notice']}\n")
    print(advice["text"])
    print(f"\n（source: {advice['source']}、使用モデル: {advice['model']}、保存: {out}）")


if __name__ == "__main__":
    main()
