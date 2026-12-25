"""字幕のレビュー画面の控えと、画面で付けた印から校正台帳の直しを作る（2026-10-17）。

北原さんは 52回目の 18分までを見て、14か所を「時刻・誤り→正しい字」の文で伝えた。全 43分を同じように
伝えるのは手間なので、画面で印を付けて正しい字を書き、それを台帳に入れる。
"""
import json

from subtitle_engine import review_ledger, review_sheet

SIDECAR = {
    "segments": [
        {"start": 0.36, "end": 3.2, "text": "こんにちは　書家の北原美麗です"},
        {"start": 216.0, "end": 218.0, "text": "つないだ所をまたぐ字幕"},
    ],
    "ranges": [[1.4, 217.99], [218.62, 351.01]],
}


def test_output_seconds_go_back_to_the_source_through_the_cut_ranges():
    ranges = SIDECAR["ranges"]
    assert review_sheet.source_time(0.0, ranges) == 1.4
    assert review_sheet.source_time(216.59, ranges) == 217.99
    assert review_sheet.source_time(216.6, ranges) == 218.63


def test_the_sheet_carries_each_caption_with_its_output_and_source_seconds():
    sheet = review_sheet.export(SIDECAR, "r53", "53回目", "raw4_concat_preview_360p.mp4")
    assert sheet["run"] == "r53" and sheet["video"] == "raw4_concat_preview_360p.mp4"
    assert sheet["duration"] == round(216.59 + 132.39, 2)
    first = sheet["captions"][0]
    assert first == {"i": 0, "s": 0.36, "e": 3.2, "src": 3.18, "t": "こんにちは　書家の北原美麗です"}
    # 字幕の真ん中（出来上がりの 217 秒）は、つないだ後ろの素材の秒
    assert sheet["captions"][1]["src"] == 219.03


def _mark(text, fix, t=100.0, src=110.0, state="open", note=""):
    return {"cap": 1, "t": t, "src": src, "text": text, "fix": fix, "state": state, "note": note}


def test_a_mark_becomes_a_correction_of_only_the_changed_words():
    new, rest = review_sheet.to_corrections([_mark("もう照明はカンカン当たってるわ\n暑いわ　焦るわ",
                                                   "もう照明はカンカン当たってるわ\n暑いわ　折れるわ",
                                                   t=707.0, src=711.8)],
                                            by="北原", day="2026-10-18", label="53回目")
    assert rest == []
    assert new == [{"id": "2026-10-18-01", "at": 711.8, "from": "焦るわ", "to": "折れるわ", "by": "北原",
                    "seen": "53回目 11:47"}]


def test_a_short_change_takes_the_neighbouring_words_so_it_lands_in_one_place():
    # 「ね」1字では行のどの「ね」か決まらない。前の塊を「、」でつないで付ける
    new, _ = review_sheet.to_corrections([_mark("それで来年はユネスコ無形文化遺産に\nなるであろうね　ね",
                                               "それで来年はユネスコ無形文化遺産に\nなるであろうね　よ")],
                                         by="北原", day="2026-10-18", label="53回目")
    assert [(c["from"], c["to"]) for c in new] == [("なるであろうね、ね", "なるであろうね、よ")]


def test_a_change_across_a_line_break_keeps_the_punctuation_of_the_line():
    # 「、」の所で改行した字幕。改行をまたいで1組にすると、行の「、」ごと置き換わる
    new, _ = review_sheet.to_corrections([_mark("「新・日本」と\nあと「一日一書」っていうやつを",
                                               "「森羅万象」と\nあと「日々是好日」っていうやつを")],
                                         by="北原", day="2026-10-18", label="53回目")
    assert [(c["from"], c["to"]) for c in new] == [("「新・日本」と", "「森羅万象」と"),
                                                   ("あと「一日一書」って", "あと「日々是好日」って")]
    line = [{"start": 770.0, "end": 775.0, "sourceStart": 770.0, "sourceEnd": 775.0,
             "text": "「新・日本」と、あと「一日一書」っていうやつを、今だったら"}]
    report = review_ledger.apply(line, {"corrections": [{**c, "at": 772.0} for c in new], "glossary": []})
    assert line[0]["text"] == "「森羅万象」と、あと「日々是好日」っていうやつを、今だったら"
    assert len(report["applied"]) == 2


def test_neighbouring_short_changes_become_one_correction_so_neither_undoes_the_other():
    # 短い直しが隣の直した塊を付けると、別々に当てたとき先の直しで後の直しの字が消えて当たらない
    # （53回目 29分10秒「なんと　なん　なん」→「なんと　なんと　皆さん」の「なん、なん」が当たらなかった）
    new, _ = review_sheet.to_corrections([_mark("なんと　なん　なん", "なんと　なんと　皆さん")],
                                         by="北原", day="2026-10-18", label="53回目")
    assert [(c["from"], c["to"]) for c in new] == [("なんと、なん、なん", "なんと、なんと、皆さん")]
    line = [{"start": 1765.0, "end": 1770.0, "sourceStart": 1765.0, "sourceEnd": 1770.0,
             "text": "なんと、なん、なん。あのプレゼント"}]
    report = review_ledger.apply(line, {"corrections": [{**c, "at": 1768.0} for c in new], "glossary": []})
    assert line[0]["text"] == "なんと、なんと、皆さん。あのプレゼント"
    assert report["missing"] == []


def test_a_long_change_next_to_a_short_one_is_written_as_one_correction():
    # 長い直しの塊を、隣の短い直しが付けて使う形も同じ（先に長い直しが当たると、短い直しの字が無くなる）
    new, _ = review_sheet.to_corrections([_mark("横島は横島パンですか　ね", "横浜　ねえ")],
                                         by="北原", day="2026-10-18", label="53回目")
    assert [(c["from"], c["to"]) for c in new] == [("横島は横島パンですか、ね", "横浜、ねえ")]


def test_a_gap_written_into_the_fix_comes_back_as_a_comma_in_the_line():
    # 塊の数が変わる直しは全体を1組にする。塊の切れ目（句読点の跡）は「、」に戻し、直しで足した切れ目も残す
    # （53回目 33分52秒「どうぞどうぞどうぞ」→「そうそう　そうです」が「そうそうそうです」と1語になっていた）
    new, _ = review_sheet.to_corrections([_mark("どうぞどうぞどうぞ", "そうそう　そうです")],
                                         by="北原", day="2026-10-18", label="53回目")
    assert [(c["from"], c["to"]) for c in new] == [("どうぞどうぞどうぞ", "そうそう、そうです")]


def test_digits_and_letters_typed_full_width_are_written_half_width():
    # 「正しくは」は日本語入力で書くので数字が全角になる（59回目の 24分58秒「６日間」）。字幕の数字と英字は
    # 半角（「30本」「Be Original」）なので、直しも半角にそろえる。「？」や全角スペースは字幕の字なので触らない
    new, _ = review_sheet.to_corrections([_mark("一週間筆取らないから", "６日間筆取らないから", t=1498.19, src=1512.91),
                                          _mark("これ何号？　ここ", "これ２９６号？　ここ", src=1937.0),
                                          _mark("エスエヌエスで見た", "ＳＮＳで見た", src=2000.0)],
                                         by="北原", day="2026-10-18", label="59回目")
    assert [(c["from"], c["to"]) for c in new] == [("一週間筆取", "6日間筆取"), ("これ何号？", "これ296号？"),
                                                    ("エスエヌエスで見た", "SNSで見た")]


def test_marks_without_a_written_fix_are_kept_for_a_person_to_read():
    marks = [_mark("ここは合ってる", "", note="音が聞き取れない"),
             _mark("問題なしの印", "問題なしの印を直した", state="ok"),
             _mark("同じ字", "同じ字")]
    new, rest = review_sheet.to_corrections(marks, by="北原", day="2026-10-18", label="53回目")
    assert new == [] and len(rest) == 3


def test_the_ledger_is_written_one_entry_per_line_and_reads_back_the_same(tmp_path):
    data = {"version": 1, "material": {"name": "対談"}, "glossary": [{"term": "剣閃", "wrong": ["剣先"]}],
            "corrections": [{"id": "a", "at": 1.0, "from": "x", "to": "y"}, {"id": "b", "at": 2.0, "from": "p", "to": "q"}]}
    text = review_sheet.dump_ledger(data)
    assert json.loads(text) == data
    assert '    {"id": "a", "at": 1.0, "from": "x", "to": "y"},' in text.splitlines()


def test_importing_marks_appends_corrections_after_the_ones_of_the_same_day(tmp_path, capsys):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"version": 1, "glossary": [], "corrections": [
        {"id": "2026-10-18-01", "at": 5.0, "from": "a", "to": "b"}]}, ensure_ascii=False), encoding="utf-8")
    marks = tmp_path / "marks.json"
    marks.write_text(json.dumps([_mark("で　焦るわけ", "で　折れるわけ", t=561.0, src=561.7)], ensure_ascii=False),
                     encoding="utf-8")
    assert review_sheet.main(["import", str(marks), "--ledger", str(ledger), "--by", "北原",
                              "--day", "2026-10-18", "--label", "53回目"]) == 0
    data = review_ledger.load(ledger)
    assert [c["id"] for c in data["corrections"]] == ["2026-10-18-01", "2026-10-18-02"]
    assert (data["corrections"][1]["from"], data["corrections"][1]["to"]) == ("焦るわけ", "折れるわけ")
    assert "直し 1 件" in capsys.readouterr().out


def test_comparing_a_rebuild_lists_only_the_captions_that_changed(capsys, tmp_path):
    approved = {"segments": [{"start": 0.0, "end": 2.0, "text": "折れるわけ"}, {"start": 2.0, "end": 4.0, "text": "久木田さん"}],
                "ranges": [[561.0, 565.0]]}
    again = {"segments": [{"start": 0.0, "end": 2.0, "text": "折れるわけ"}, {"start": 2.0, "end": 4.0, "text": "藤田さん"}],
             "ranges": [[561.0, 565.0]]}
    assert review_sheet.compare(approved, approved) == []
    assert review_sheet.compare(approved, again) == [{"src": 563.0, "approved": ["久木田さん"], "again": ["藤田さん"]}]
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(approved, ensure_ascii=False), encoding="utf-8")
    b.write_text(json.dumps(again, ensure_ascii=False), encoding="utf-8")
    assert review_sheet.main(["compare", str(a), str(b)]) == 1
    assert "違い 1 か所" in capsys.readouterr().out
    assert review_sheet.main(["compare", str(a), str(a)]) == 0


def test_the_readings_beside_the_material_are_found_by_its_content_key(tmp_path):
    """印の候補には、素材の隣の文字起こしのキャッシュ（1回目・2回目・3回目の控え）を使う。"""
    from subtitle_engine.video_hash import content_digest
    material = tmp_path / "m.mp4"
    material.write_bytes(b"\x00" * 4096)
    key = content_digest(material)[:8]
    (tmp_path / f"_gemini_c30q_{key}.jsonl").write_text(
        json.dumps({"start": 1.0, "end": 2.0, "text": "一回目"}, ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp_path / f"_gemini_c30qb2_{key}.jsonl").write_text(
        json.dumps({"start": 1.0, "end": 2.0, "text": "二回目"}, ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp_path / f"_gemini_c30qc_{key}.chunks.journal").write_text(
        json.dumps({"offset": 0.0, "duration": 5.0, "model": "m",
                    "segments": [{"start": 1.0, "end": 2.0, "text": "三回目"}]}, ensure_ascii=False) + "\n",
        encoding="utf-8")
    got = review_sheet.readings_beside(material)
    assert {k: [s["text"] for s in v] for k, v in got.items()} == \
        {"2回目": ["二回目"], "3回目": ["三回目"], "1回目": ["一回目"]}
    assert review_sheet.readings_beside(tmp_path / "missing.mp4") == {}


# ── 人に見せる前の仕上げ（prereview・2026-12-08 第2回） ──

def _pre_inputs():
    sidecar = {"ranges": [[0.0, 30.0]], "segments": [
        {"start": 0.0, "end": 3.0, "text": "上野正美先生です"},
        {"start": 3.0, "end": 12.0, "text": "そうそう　任せるしか\nもう本当神様のような..."},
        {"start": 12.0, "end": 14.0, "text": "脳卒中"},
        {"start": 14.0, "end": 16.0, "text": "はい"},
    ]}
    sheet = {"run": "r", "label": "l", "video": "v.mp4", "captions": [], "flags": [
        {"i": 2, "score": 4, "why": "x", "by": ["音声認識"], "tier": 2, "options": [{"t": "脳外科", "by": ["音声認識"]}]},
        {"i": 3, "score": 4, "why": "x", "by": ["音声認識"], "tier": 2, "options": []},
    ]}
    reading = {"glossary": [{"term": "上野雅巳", "wrong": ["上野正美"]}],
               "items": [{"i": 2, "act": "ask"}, {"i": 3, "act": "ok"}],
               "cuts": [{"from_i": 0, "to_i": 0, "rec": "ask", "why": "試し"}]}
    return sidecar, sheet, reading


def test_prereview_applies_glossary_punct_split_and_cuts():
    from subtitle_engine import prereview
    sidecar, sheet, reading = _pre_inputs()
    sc, sh, log = prereview.build(sidecar, sheet, reading, {"2": {"pick": 1, "conf": 0.9, "options": ["脳外科"]}})
    texts = [s["text"] for s in sc["segments"]]
    assert texts[0] == "上野雅巳先生です"
    assert "..." not in "".join(texts)
    # 9 秒の 2 行の字幕は 2 枚に分かれる（S10）
    assert texts[1:3] == ["そうそう　任せるしか", "もう本当神様のような"]
    assert texts[3] == "脳外科"          # 聞き直しの確かな答えを入れた
    assert sh["flags"] == []               # ok と確かな答えの所は要確認から外れた
    assert sh["cuts"][0]["first"] == 0 and sh["cuts"][0]["rec"] == "ask"
    assert log["stats"]["split"] == 1 and log["stats"]["fix_relisten"] == 1


def test_prereview_keeps_unsure_answers_as_options():
    from subtitle_engine import prereview
    sidecar, sheet, reading = _pre_inputs()
    _, sh, _ = prereview.build(sidecar, sheet, reading,
                               {"2": {"pick": -1, "conf": 0.5, "heard": "脳外科を", "para": "", "options": ["脳外科"]}})
    flag = sh["flags"][0]
    assert flag["tier"] == 1 and [o["t"] for o in flag["options"]] == ["脳外科", "脳外科を"]


def _take_segments():
    texts = ["美麗チャンネル第2回目が\n始まりました", "本日のゲストは", "カメラが混線しまして", "もういっぺんや",
             "4 3 2", "はい　みなさんこんにちは", "美麗チャンネル第2回目が\n始まりました", "本日のゲストは"]
    texts += [f"話{n}" for n in range(30)]
    texts += ["どうもありがとうございました", "はい\nオッケーです", "どんな大きさがいいですか", "誰が書いたかが大事やで"]
    return [{"start": float(k * 3), "end": float(k * 3 + 2.5), "text": t} for k, t in enumerate(texts)]


def test_S32_retake_opening_and_after_ok_become_cut_candidates():
    from subtitle_engine import prereview
    segs = _take_segments()
    cuts = prereview.auto_cuts(segs)
    assert [(c["from_i"], c["to_i"], c["rec"]) for c in cuts] == [(0, 4, "cut"), (39, 41, "cut")]
    assert all(c["auto"] for c in cuts) and "カウント" in cuts[0]["why"]


def test_S32_one_opening_and_no_ok_give_no_cut_candidates():
    from subtitle_engine import prereview
    segs = [s for k, s in enumerate(_take_segments()) if k >= 5 and k != 39]
    assert prereview.auto_cuts(segs) == []


def test_S32_staff_talk_in_the_middle_becomes_a_cut_candidate():
    from subtitle_engine import prereview
    rows = [(0, 3, "書いていただきます"), (6, 8, "はい　どうでしょうか?　こんな感じ"), (8.4, 10, "これでいいかな?\nオッケー"),
            (10.1, 11, "はい　じゃあ先生"), (15, 18, "書きました"), (18.1, 20, "オッケーって言ったら\nみんな拍手してね")]
    segs = [{"start": float(a), "end": float(b), "text": t} for a, b, t in rows]
    got = prereview.staff_talk(segs)
    assert [(c["from_i"], c["to_i"], c["rec"]) for c in got] == [(1, 3, "cut")]
    segs[2]["text"] = "オッケー"
    segs[1]["text"] = "そう言ったら向こうは"
    assert prereview.staff_talk(segs) == []   # 段取りの確かめの言葉が無ければ、話の中の返事とみなす


def test_S32_auto_cut_candidates_reach_the_sheet_unless_claude_already_has_them():
    from subtitle_engine import prereview
    sidecar = {"ranges": [[0.0, 200.0]], "segments": _take_segments()}
    sheet = {"run": "r", "label": "l", "video": "v.mp4", "captions": [], "flags": []}
    reading = {"items": [], "cuts": [{"from_i": 0, "to_i": 4, "rec": "cut", "why": "Claude の読み"}]}
    sc, sh, _ = prereview.build(sidecar, sheet, reading, {})
    assert [(c["why"], c.get("auto", False)) for c in sh["cuts"]][0] == ("Claude の読み", False)
    assert len(sh["cuts"]) == 2 and sh["cuts"][1]["auto"] is True
    # 候補は入れない（字幕は消えない）
    assert len(sc["segments"]) == len(sidecar["segments"])


def test_S33_paraphrase_is_only_an_option_and_never_replaces_the_caption():
    from subtitle_engine import prereview
    sidecar, sheet, reading = _pre_inputs()
    reading["items"].append({"i": 0, "act": "ok", "para": "上野先生です"})
    sc, sh, _ = prereview.build(sidecar, sheet, reading, {"2": {"pick": 0, "conf": 0.9, "para": "脳の病気", "options": []}})
    assert sc["segments"][0]["text"] == "上野雅巳先生です"
    flag = [f for f in sh["flags"] if f["i"] == 0][0]
    assert [o["t"] for o in flag["options"]] == ["上野先生です"] and flag["by"] == ["意訳案"]


def test_apply_marks_fixes_text_and_removes_cut_spans_from_ranges_and_times():
    from subtitle_engine import prereview
    sidecar = {"ranges": [[10.0, 20.0], [30.0, 40.0]], "segments": [
        {"start": 0.0, "end": 2.0, "text": "撮り直し前"},
        {"start": 3.0, "end": 5.0, "text": "本番"},
        {"start": 6.0, "end": 9.0, "text": "5 年経ってない"},
        {"start": 12.0, "end": 14.0, "text": "オッケーです"},
        {"start": 15.0, "end": 18.0, "text": "雑談"},
    ]}
    marks = [{"cap": 0, "cut": True, "cutTo": 0, "state": "fixed"},
             {"cap": 2, "fix": "5 年書いてない", "state": "fixed"},
             {"cap": 3, "cut": True, "cutTo": 4, "state": "fixed"}]
    out, log = prereview.apply_marks(sidecar, marks)
    assert [s["text"] for s in out["segments"]] == ["本番", "5年書いてない"]
    # 頭は 0〜2.7 秒（次の出だしの 0.3 秒前）を抜き、OK からは 9.3 秒〜終わりを抜く
    assert out["segments"][0]["start"] == 0.3 and out["segments"][1]["end"] == 6.3
    assert out["ranges"] == [[12.7, 19.3]]
    assert log["seconds_after"] == 6.6


def test_apply_marks_middle_cut_does_not_eat_the_silent_part_after_it():
    from subtitle_engine import prereview
    sidecar = {"ranges": [[0.0, 60.0]], "segments": [
        {"start": 0.0, "end": 2.0, "text": "書いていただきます"},
        {"start": 3.0, "end": 5.0, "text": "紙はこんな感じ"},
        {"start": 30.0, "end": 32.0, "text": "書けました"},   # 5〜30 秒は揮毫（字幕なし）
    ]}
    out, log = prereview.apply_marks(sidecar, [{"cap": 1, "cut": True, "cutTo": 1, "state": "fixed"}])
    assert log["cuts"][0]["s"] == 2.5 and log["cuts"][0]["e"] == 5.5
    assert out["ranges"] == [[0.0, 2.5], [5.5, 60.0]]
