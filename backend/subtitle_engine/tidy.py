"""見せる前の点検（qc_rules）で毎回止まる所のうち、決まりだけで直せる物を先に直す（AI なし・0円）。

- 名前: 台本にある名前の1字違いと、名字の後の下の名前だけが違う物（「さん」「先生」などが続くとき）。
  ゲストの勤め先（5字以上）の1字違いと、勤め先のすぐ後ろの役職の聞き違い（「〇〇病院委員長」）も
- 音が同じで字が違う物のうち、番組で答えが決まっている物（``spelling``）
- 同じ言葉の書き方の混ざり: この回で多い方にそろえる（``even``）
- カットを少しだけまたぐ字幕: 端をカットの所にそろえる（``across``）
- 2行目の頭に落ちた、前の語に付く字（``heads``）
- 読めない速さの字幕: 前後の字幕の余っている時間を、合わせて 0.5 秒ずつまで借りる
- カットの後に残った、字幕の無い1秒に満たない映像: 落として、後ろの字幕の時刻を詰める

聞き違いの直しは仕上げの読み手（``final_reader``）と人の仕事。ここでは言葉の中身を変えない。
"""
from __future__ import annotations

import re

SHORT_RANGE = 1.0     # qc_rules.SHORTEST_RANGE と同じ
READ_CHARS = 16.5     # 1秒に読む字。点検の線（18）より少し余裕を持つ
SPARE_CHARS = 12.0    # 時間を貸す側に残す速さ
SPARE_SEC = 1.0       # 時間を貸す側に残す秒
BORROW = 0.5
LINE = 18             # 1行の字数（S08）
FAST_MIN = 8          # これより短い字幕は速さを問わない
AFTER_NAME = r"(?=先生|さん|さま|様|氏|です|でした|と申)"

PLAIN_CHECK = r"(?<!がん)(?<!癌)(?<!ガン)(?<!科)(?<!歯)検診"   # がん検診・歯科検診などは「検診」が正しい
SOUNDS = {"院長": ("委員長", "医院長", "因長"), "副学長": ("福学長", "副学生"), "学長": ("楽長", "学調"),
          "館長": ("艦長", "官長"), "会長": ("海長",), "社長": ("車長",)}   # 音が同じか近い、役職の聞き違い


# 公開した回（第1回・第2回）で、どちらもほぼ仮名だけだった書き方
KANA = (("下さ(?=い)", "くださ"), ("凄(?=[いくかす])", "すご"), ("まぁ", "まあ"), ("頂(?=[いきくけこ])", "いただ"),
        ("出来(?=る|ない|なく|ます|ませ|まし|て|れば)", "でき"))

DRAWN = "絵|画|イラスト|デッサン|似顔"   # 絵を描く話
DREAMS = "思い描|夢|将来|未来|理想|想像|世界|物語|人物|人生|イメージ|構想|心に|弧|線"   # 心に描く話
SICK = "病院|病気|医者|医師|医院|患者|症状|診察|受診|外来|救急|痛|熱が|具合|体調"   # 「診る」の話


def _flat(text: str) -> str:
    return re.sub(r"[\s　]", "", text)


def right_name(text: str, name: str, family: str = "") -> str:
    """名前の聞き違いを台本の字にする。改行や空白をまたぐ名前は触らない。"""
    if len(name) < 4:
        return text
    for i in range(len(text) - len(name) + 1):
        w = text[i:i + len(name)]
        if w != name and sum(x != y for x, y in zip(w, name, strict=True)) == 1:
            if w[-1] != name[-1] and re.match(AFTER_NAME, text[i + len(name) - 1:]):   # 「山田太先生」。名前の最後の字が落ちている
                return right_name(text[:i] + name + text[i + len(name) - 1:], name, family)
            text = text[:i] + name + text[i + len(name):]
    if family and name.startswith(family) and len(name) > len(family):
        text = re.sub(re.escape(family) + rf"(?!先生)[一-龥々]{{{len(name) - len(family)}}}{AFTER_NAME}", name, text)
    return text


def right_title(text: str, title: str) -> str:
    """「堀川記念病院 院長」のような肩書きの1つを正として、勤め先の1字違いと、その後ろの役職の聞き違いを直す。"""
    org, *post = title.split()
    if len(org) < 5:
        return text
    text = right_name(text, org)
    for role in post:
        plain = role.lstrip("前元現")
        for wrong in SOUNDS.get(plain, ()):
            text = re.sub(rf"({re.escape(org)}[\s　]*[前元現]?){wrong}", rf"\g<1>{plain}", text)
    return text


def names(segments: list[dict], people: list[tuple[str, str]], titles: list[str] | None = None) -> list[str]:
    """字幕の名前と肩書きを直す（segments を書き換える）。直した所の説明を返す。"""
    said = []
    for s in segments:
        new = s["text"]
        for name, family in people:
            new = right_name(new, name, family)
        for title in titles or []:
            new = right_title(new, title)
        if new != s["text"]:
            said.append(f"{s['start']:.1f} 秒 {_flat(s['text'])} → {_flat(new)}")
            s["text"] = new
    return said


def spelling(segments: list[dict], words: list[str], medical: bool = False) -> list[str]:
    """音が同じで字が違う物のうち、この番組では答えが決まっている物を直す（2026-12-24、第1回・第2回の聞き違いの型分け）。

    - 「描く」→「書く」（書道の番組。絵・夢・将来の話をしている字幕は触らない）
    - 大切な言葉（色紙の字）の1字違い（一所懸命 → 一生懸命）
    - ``medical``（医師の回）: 前後の字幕まで見て病院や患者の話のときだけ、診てもらう・診てくれる。作品や動画を見る話は触らない
    - 健診と検診は、同じ回で多いほうが「健診」ならそろえる（がん検診などは触らない）
    """
    said = []
    whole = "".join(s["text"] for s in segments)
    checkup = medical and whole.count("健診") > len(re.findall(PLAIN_CHECK, whole))
    for k, s in enumerate(segments):
        new = s["text"]
        around = "".join(_flat(x["text"]) for x in segments[max(0, k - 1):k + 2])
        before = _flat(segments[k - 1]["text"]) if k else ""   # 「将来を／描ける」と字幕がまたがることがある
        if not re.search(DRAWN, new) and not re.search(DREAMS, before + _flat(new)):
            new = re.sub("描(?=[いきくけこか])", "書", new)
        new = re.sub("第一回", "第1回", new)
        for wrong, right in KANA:
            new = re.sub(wrong, right, new)
        for w in words:
            new = right_name(new, w)
        if medical and re.search(SICK, around) and not re.search("作品|動画|YouTube|チャンネル|番組|写真|こちら|これを|字を|書を", _flat(new)):
            new = re.sub(r"(?<!方に)(?<!さんに)(?<!みんなに)(?<!様に)見て(?=もら|くれ|くださ|あげ|いただ|頂)", "診て", new)
        if checkup:
            new = re.sub(PLAIN_CHECK, "健診", new)
        if new != s["text"]:
            said.append(f"{s['start']:.1f} 秒 {_flat(s['text'])} → {_flat(new)}")
            s["text"] = new
    return said


# 同じ言葉の2つの書き方（探す形, 見せる字）。意味で書き分ける物（言う／いう、時／とき、事／こと、本当／ほんと）は入れない
EVEN = ((("(?<![一-龥])分か(?=[らりるっんれ])", "分か"), ("(?<![ぁ-ん])わか(?=らな|りま|りやす|る|った|って)", "わか")),
        (("一番(?!目|手|弟子)", "一番"), ("(?<![0-9０-９第])1番(?!目|手|弟子|[0-9])", "1番")),
        (("皆さん", "皆さん"), ("みなさん", "みなさん")),
        (("子供", "子供"), ("子ども", "子ども")),
        (("綺麗", "綺麗"), ("きれい", "きれい")),
        (("(?<!安)全て", "全て"), ("すべて", "すべて")),
        (("是非", "是非"), ("ぜひ", "ぜひ")),
        (("例えば", "例えば"), ("たとえば", "たとえば")),
        (("沢山", "沢山"), ("たくさん", "たくさん")),
        (("面白(?=い|く|か|そ)", "面白"), ("おもしろ(?=い|く|か|そ)", "おもしろ")))
EVEN_MAIN = 3         # 多い方がこの回数以上で、少ない方の 3 倍を超えるときだけそろえる


def _even(segments: list[dict]) -> list[tuple[str, str, str]]:
    """この回でそろえる物（少ない方の探す形・字・多い方の字）。"""
    whole, out = "\n\n".join(s["text"] for s in segments), []
    for pair in EVEN:
        (few, few_word), (many, many_word) = sorted(pair, key=lambda p: len(re.findall(p[0], whole)))
        a, b = len(re.findall(few, whole)), len(re.findall(many, whole))
        if a and b >= EVEN_MAIN and b > 3 * a:
            out.append((few, few_word, many_word))
    return out


def uneven(segments: list[dict]) -> list[tuple[dict, str, str]]:
    """書き方が回の中でそろっていない字幕と、少ない方・多い方の字。"""
    return [(s, few_word, many_word) for few, few_word, many_word in _even(segments) for s in segments if re.search(few, s["text"])]


def even(segments: list[dict]) -> list[str]:
    """同じ言葉の書き方を、この回で多い方にそろえる（segments を書き換える）。"""
    from subtitle_engine import text_formatter as tf
    said = []
    for few, _, many_word in _even(segments):
        for s in segments:
            new = re.sub(few, many_word, s["text"])
            if new != s["text"] and all(tf.display_width(x) <= LINE for x in new.split("\n")):
                said.append(f"{s['start']:.1f} 秒 {_flat(s['text'])} → {_flat(new)}")
                s["text"] = new
    return said


SNAP = 0.3            # カットからこの秒までのはみ出しは、カットの所で切る
SNAP_KEEP = 1.0       # 切った後に残す秒


def across(segments: list[dict], cuts: list[float]) -> list[str]:
    """カットを少しだけまたぐ字幕の端を、カットの所にそろえる（決まり S14）。続いている隣の字幕の端も動かす。

    第2回は、確認の印で切った後の字幕 13 枚がカットをまたぎ、うち 6 枚は 0.3 秒以内だった（2026-12-31）。"""
    said = []
    for c in cuts:
        for i, s in enumerate(segments):
            a, b = float(s["start"]), float(s["end"])
            if not a < c - 0.05 or not b > c + 0.05:
                continue
            key, other, end = ("end", i + 1, "start") if b - c <= c - a else ("start", i - 1, "end")
            if min(b - c, c - a) > SNAP or max(b - c, c - a) < SNAP_KEEP:
                continue
            if 0 <= other < len(segments) and abs(float(segments[other][end]) - float(s[key])) < 0.05:
                segments[other][end] = round(c, 3)
            s[key] = round(c, 3)
            said.append(f"{a:.1f} 秒 {_flat(s['text'])}: カット {c:.1f} 秒でそろえた")
    return said


def heads(segments: list[dict]) -> list[str]:
    """2行目の頭に落ちた「ね」「たんですけど」「しての」「ための」を、1行目へ戻す。字は変えず、改行の所だけを動かす。

    直しを当てた字幕は元の改行を引きつぐので、整形の折り方（``text_formatter._pull_back``）が効かないことがある。
    1行目に入らなければ折り直し、それでも入らなければ触らない。"""
    from subtitle_engine import text_formatter as tf
    said = []
    for s in segments:
        if s["text"].count("\n") != 1:
            continue
        a, b = s["text"].split("\n")
        k = len(b) if b in ("ね", "よ") else tf._pull_back(a, b)
        if not k:
            continue
        k += bool(re.match(r"ね(?![ぁ-ん])", b[k:]))     # 「近寄りが／たいね雰囲気」の「ね」
        new = a + b[:k] + "\n" + b[k:].lstrip("　 ")
        if tf.display_width(a + b[:k]) > LINE:
            folded = tf._wrap_lines(tf._phrases(a + b, LINE), LINE, 2)
            if folded is None:
                continue
            new = folded[0]
        s["text"] = "\n".join(x.strip("　 ") for x in new.split("\n") if x.strip("　 "))
        said.append(f"{s['start']:.1f} 秒 {a}／{b} → {s['text'].replace(chr(10), '／')}")
    return said


def pace(segments: list[dict]) -> list[int]:
    """読めない速さの字幕に、前後の余っている時間を足す（segments を書き換える）。足りた字幕の番号を返す。"""
    done = []
    for i, s in enumerate(segments):
        chars = len(_flat(s["text"]))
        short = chars / READ_CHARS - (s["end"] - s["start"])
        if chars < FAST_MIN or short <= 0:
            continue
        for k, side in ((i + 1, "end"), (i - 1, "start")):   # 声の後に延ばす方が、先に出すより見やすい
            if short <= 0:
                break
            other = segments[k] if 0 <= k < len(segments) else None
            if other is None:
                free = BORROW if side == "end" else min(BORROW, s["start"])
                gap = free
            else:
                gap = max(0.0, other["start"] - s["end"] if side == "end" else s["start"] - other["end"])
                keep = max(SPARE_SEC, len(_flat(other["text"])) / SPARE_CHARS)
                free = min(BORROW, gap + max(0.0, other["end"] - other["start"] - keep))
            take = min(short, free)
            if take <= 0:
                continue
            into = max(0.0, take - gap)
            if side == "end":
                s["end"] = round(s["end"] + take, 3)
                if other is not None and into:
                    other["start"] = round(other["start"] + into, 3)
            else:
                s["start"] = round(s["start"] - take, 3)
                if other is not None and into:
                    other["end"] = round(other["end"] - into, 3)
            short -= take
        if short <= 1e-6:
            done.append(i)
    return done


def slivers(ranges: list, segments: list[dict]) -> tuple[list[list[float]], int]:
    """字幕の無い、1秒に満たない映像を落とす（segments の時刻を詰める）。返り値は（残す区間, 落とした数）。"""
    kept, at, gone = [], 0.0, 0
    for a, b in ranges:
        size = float(b) - float(a)
        if size < SHORT_RANGE and len(ranges) > 1 and not any(
                s["start"] < at + size and s["end"] > at + 0.05 for s in segments):
            for s in segments:
                if s["start"] >= at:
                    s["start"], s["end"] = round(s["start"] - size, 3), round(s["end"] - size, 3)
            gone += 1
            continue
        kept.append([a, b])
        at += size
    return kept, gone


SCRAP = 4             # これ以下の字数の字幕を切れ端の候補にする
SCRAP_GAP = 0.6       # 次の字幕との間がこれより空けば、別の話として残す
SCRAP_SHOW = 7.0      # つないだ後に出てよい秒（決まり S10）
SCRAP_LONG = 2.0      # 「で」だけがこれより長く出ていれば、前の字幕の時刻が早すぎる
SCRAP_FAST = 10.0     # 1秒にこれより多い字の字幕は、時刻が詰まっているとみなす
JOINS = {"今", "やっぱり", "だから", "もう", "でも", "ただ", "また", "それで", "それから", "つまり"}


def _spread_back(done: list[dict], end: float) -> bool:
    """直前の字幕（と、その前の詰まった字幕）を、``end`` まで字数で割り直す。収まらなければ触らない。

    第2回では、4秒分の話の字幕が 0.8 秒と 2 秒に詰まり、残りの 5.7 秒に「で」だけが出ていた。"""
    def size(x):
        return max(len(_flat(x["text"])), 1)
    if not done or end - float(done[-1]["end"]) > SCRAP_SHOW + SCRAP_GAP:
        return False
    k = len(done) - 1
    while k > 0 and float(done[k]["start"]) - float(done[k - 1]["end"]) <= SCRAP_GAP \
            and size(done[k - 1]) / max(float(done[k - 1]["end"]) - float(done[k - 1]["start"]), 0.01) > SCRAP_FAST:
        k -= 1
    run, a = done[k:], float(done[k]["start"])
    per = (end - a) / sum(size(x) for x in run)
    if any(size(x) * per > SCRAP_SHOW for x in run):
        return False
    for x in run:
        x["start"], a = round(a, 3), a + size(x) * per
        x["end"] = round(a, 3)
    return True


def scraps(segments: list[dict]) -> tuple[list[dict], int]:
    """1枚だけ浮いた短い切れ端を次の字幕にまとめる。返り値は (字幕, 減った枚数)。

    次の字幕が同じ言葉で始まる言いかけ（「40歳」「40歳から…」）と、つなぎの「で」だけの字幕は消し、
    「今」「だから」などは次の字幕の頭に付ける。第2回の人の版は4字以下が 14 枚、自動の案は 34 枚だった。
    「はい」だけの字幕は、画面に出さないで記録に残す決まりなので触らない。"""
    from subtitle_engine import text_formatter as tf
    out, i, less = [], 0, 0
    segments = [dict(s) for s in segments]
    while i < len(segments):
        s, n = segments[i], segments[i + 1] if i + 1 < len(segments) else None
        t = _flat(s["text"])
        i += 1
        if n is None or not 0 < len(t) <= SCRAP or tf.is_standalone_omittable(t) \
                or float(n["start"]) - float(s["end"]) > SCRAP_GAP:
            out.append(s)
            continue
        if t == "で" and float(s["end"]) - float(s["start"]) > SCRAP_LONG:   # 前の字幕の声がここに掛かっている
            if _spread_back(out, float(s["end"])):
                less += 1
            else:
                out.append(s)
            continue
        after, fits = _flat(n["text"]), float(n["end"]) - float(s["start"]) <= SCRAP_SHOW
        if t == "で" or (after.startswith(t) and len(after) > len(t)):
            less += 1
            if fits:
                n["start"] = s["start"]
            continue
        if t in JOINS and fits:
            one = tf.split_into_captions(t + "　" + n["text"].replace("\n", ""), tf.get_max_chars_from_template(),
                                         tf.get_max_lines_from_template())
            if len(one) == 1:
                n.update(start=s["start"], text=one[0])
                less += 1
                continue
        out.append(s)
    return out, less
