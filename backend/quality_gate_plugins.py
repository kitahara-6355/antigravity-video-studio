"""
quality_gate_plugins.py — 品質ゲートプラグインアーキテクチャ

憲法§3.2「プラグインアーキテクチャ」に準拠。
QualityGateWorkerのチェック項目を独立プラグインとして分離し、
フェーズ2-4のモデルチェンジが「プラグインの追加」だけで実現できる設計。

プラグインの追加方法:
  1. QualityCheckPlugin を継承して新クラスを作成
  2. PLUGIN_REGISTRY に登録
  3. 完了。QualityGateWorker が自動的にロードする。

AI技術進化対応:
  - 各プラグインは独立しているため、個別にAI版へ差し替え可能
  - analyze() が Dict を返すため、LLM解析結果も統合可能
"""

import logging
import json
import subprocess
from abc import ABC, abstractmethod
from typing import Dict, List, Any, Optional
from pathlib import Path

logger = logging.getLogger(__name__)


# ============================================================
# プラグイン基底クラス
# ============================================================

class QualityCheckPlugin(ABC):
    """
    品質チェックプラグインの基底クラス。
    
    全てのプラグインは以下を実装する:
      - name: プラグイン名
      - category: カテゴリ（core/template/broadcast/youtube/accessibility）
      - analyze(): 減点とフィードバックを返す
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """プラグイン名"""
        ...
    
    @property
    @abstractmethod
    def category(self) -> str:
        """カテゴリ（core/template/broadcast/youtube/accessibility）"""
        ...
    
    @abstractmethod
    def analyze(self, ctx: Any, template_config: Any = None) -> Dict:
        """
        品質チェックを実行。
        
        Returns:
            {
                "deductions": int,   # 減点数
                "feedback": [str],   # フィードバックメッセージ
                "details": dict,     # 詳細データ（オプション）
            }
        """
        ...


# ============================================================
# コアプラグイン（フェーズ0: 基本チェック）
# ============================================================

class FileSizeCheck(QualityCheckPlugin):
    """ファイルサイズ基本チェック"""
    name = "file_size_check"
    category = "core"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if ctx.preview_path and Path(ctx.preview_path).exists():
            file_size = Path(ctx.preview_path).stat().st_size
            if file_size < 1024:
                deductions = 30
                feedback.append("ファイルサイズが異常に小さい")
            elif file_size < 10 * 1024 * 1024:
                deductions = 3
                feedback.append("ファイルサイズが小さい（低画質の可能性）")
        else:
            deductions = 20
            feedback.append("プレビューファイルが存在しない")
        
        return {"deductions": deductions, "feedback": feedback}


class SegmentQualityCheck(QualityCheckPlugin):
    """セグメント品質チェック"""
    name = "segment_quality_check"
    category = "core"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if ctx.segments:
            empty = sum(1 for s in ctx.segments if not s.get("text", "").strip())
            ratio = empty / len(ctx.segments)
            if ratio > 0.3:
                deductions = 10
                feedback.append(f"空セグメント率が高い ({ratio:.0%})")
        
        return {"deductions": deductions, "feedback": feedback}


class AIRuleCheck(QualityCheckPlugin):
    """AIカスタムルール＋過去パターン予測"""
    name = "ai_rule_check"
    category = "core"
    
    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []
        
        try:
            from quality_gate_ai import ai_quality_checker
            subtitle_text = " ".join(s.get("text", "") for s in ctx.segments[:50])
            if subtitle_text:
                for issue in ai_quality_checker.check_custom_rules(subtitle_text):
                    deductions += 15 if issue["severity"] == "error" else 5
                    feedback.append(f"[{issue['rule_name']}] {issue['message']}")
                
                for pred in ai_quality_checker.predict_issues(subtitle_text):
                    feedback.append(f"⚠ {pred}")
        except ImportError:
            logger.debug("quality_gate_ai not available — AI rule check skipped")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
        except (AttributeError, TypeError, ValueError, KeyError, RuntimeError) as e:
            logger.warning(f"AI rule check failed with expected error: {e}", exc_info=True)
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
        
        return {"deductions": deductions, "feedback": feedback, "checked": checked}


# ============================================================
# テンプレート基準プラグイン（フェーズ1: 100点必達）
# ============================================================

class SubtitleSpeedCheck(QualityCheckPlugin):
    """字幕表示速度チェック（2層構造: 表示速度 + 発話速度）

    NHK基準の4文字/秒は「表示字幕のテロップ速度」を規定しており、
    「話者の発話速度」とは別指標である。

    - 表示速度: format_segments適用後のテキストで判定（NHK基準: 4文字/秒）
    - 発話速度: Whisper生セグメントで判定（自然な日本語: 5-8文字/秒、8超で警告）
    """
    name = "subtitle_speed_check"
    category = "template"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}

        # テンプレート設定がなくてもNHK放送基準のデフォルト値で最低限チェック
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            max_cps = template_config.get_subtitle_rules().get("chars_per_second", 4)
        else:
            tmpl_id = "業界標準"
            max_cps = 4  # NHK字幕基準: 4文字/秒（表示速度）

        # ━━━ 表示速度チェック（NHK基準: 4文字/秒） ━━━
        # NHK基準は「長い字幕テロップを読む時間」を規定。
        # 短い字幕（8文字以下）は一目で読めるため、速度チェック対象外。
        MIN_CHARS_FOR_SPEED_CHECK = 8  # この文字数以下は速度チェックをスキップ
        display_violations = 0
        checked_segs = 0
        for seg in ctx.segments:
            text = seg.get("text", "")
            dur = seg.get("end", 0) - seg.get("start", 0)
            if dur <= 0:
                continue
            # 表示字幕速度: 改行で分割された各行の最長行で判定
            lines = text.split("\n")
            max_line_len = max((len(line) for line in lines), default=0)
            # 短い字幕はスキップ（一目で読める）
            if max_line_len <= MIN_CHARS_FOR_SPEED_CHECK:
                continue
            checked_segs += 1
            display_cps = max_line_len / dur
            # NHK基準の2倍（8文字/秒）を超えたら表示速度違反
            if display_cps > max_cps * 2:
                display_violations += 1

        # ━━━ 発話速度チェック（自然な日本語: 5-8文字/秒） ━━━
        # 10文字/秒を超える極端に速い発話のみ警告（減点は軽微）
        # 短いセグメント（5文字以下）は除外
        speech_violations = 0
        SPEECH_MAX_CPS = 10  # 極端に速い発話のみ検出
        MIN_CHARS_FOR_SPEECH = 5
        for seg in ctx.segments:
            text = seg.get("text", "")
            dur = seg.get("end", 0) - seg.get("start", 0)
            if dur > 0 and len(text) > MIN_CHARS_FOR_SPEECH and len(text) / dur > SPEECH_MAX_CPS:
                speech_violations += 1

        # ━━━ スコアリング ━━━
        total_segs = max(len(ctx.segments), 1)
        checked_base = max(checked_segs, 1)

        # 表示速度違反（重い減点: NHK基準の根幹）
        if display_violations > 0:
            display_ratio = display_violations / checked_base
            if display_ratio > 0.2:
                deductions += 10
                feedback.append(
                    f"📺 [{tmpl_id}] 表示字幕速度超過: {display_violations}/{checked_segs}件が"
                    f"基準({max_cps}文字/秒)の2倍超 ({display_ratio:.0%})")
            elif display_ratio > 0.05:
                deductions += 5
                feedback.append(
                    f"⚠ [{tmpl_id}] 表示字幕速度注意: {display_violations}件")

        # 発話速度違反（軽い減点: 話者の速度は制御できない）
        if speech_violations > 0:
            speech_ratio = speech_violations / total_segs
            if speech_ratio > 0.3:
                deductions += 3
                feedback.append(
                    f"💬 [{tmpl_id}] 発話速度が速い区間: {speech_violations}件"
                    f" ({speech_ratio:.0%}) — 字幕分割を推奨")
            elif speech_ratio > 0.1:
                deductions += 1
                feedback.append(
                    f"💬 [{tmpl_id}] 発話速度注意: {speech_violations}件")

        return {"deductions": deductions, "feedback": feedback}


class SubtitleLineCheck(QualityCheckPlugin):
    """1行文字数チェック（max_chars_per_line）"""
    name = "subtitle_line_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            max_cpl = template_config.get_subtitle_rules().get("max_chars_per_line", 15)
        else:
            tmpl_id = "業界標準"
            # 字幕の整形と同じ既定値で測る（1行 18 字・2026-10-06 ユーザー了承）。放送の 15 字の
            # ままだと、整形どおりの字幕が毎回「長い行」として 5 点引かれる
            try:
                from template_constants import _DEFAULT_SUBTITLE_RULES
                max_cpl = int(_DEFAULT_SUBTITLE_RULES["max_chars_per_line"])
            except (ImportError, KeyError, TypeError, ValueError):
                max_cpl = 15  # テレビ放送標準: 15文字/行
        long_lines = 0
        # 整形と同じ幅で測る（半角は 0.5。「ここ Be Original 書いてください」は22字・幅15.5）
        from subtitle_engine.text_formatter import display_width

        for seg in ctx.segments:
            for line in seg.get("text", "").split("\n"):
                if display_width(line) > max_cpl:
                    long_lines += 1
        
        if long_lines > 3:
            deductions = 5
            feedback.append(
                f"📺 [{tmpl_id}] 長い字幕行: {long_lines}件が"
                f"基準({max_cpl}文字/行)を超過")
        
        return {"deductions": deductions, "feedback": feedback}


class HookCheck(QualityCheckPlugin):
    """冒頭フックチェック（hook_window_seconds）"""
    name = "hook_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            hook_window = template_config.get_engagement_rules().get("hook_window_seconds", 5)
        else:
            tmpl_id = "業界標準"
            hook_window = 5  # YouTube平均離脱基準: 5秒
        first_start = ctx.segments[0].get("start", 0)
        
        if first_start > hook_window:
            deductions = 15
            feedback.append(
                f"🎬 [{tmpl_id}] 冒頭フック欠如: 最初の発話が"
                f"{first_start:.1f}秒目（基準: {hook_window}秒以内）")
        
        return {"deductions": deductions, "feedback": feedback}


# 間の後の話し始めのうち、字幕が早すぎ・遅すぎの割合の上限。合わせる前の実測は 21.5%、合わせた後は 8.1%
SYNC_OFF_RATIO_MAX = 0.15
# これより短く出る字幕は読めない
FLASH_SEC = 0.5


def _lost_lines(gone: list, rows: list) -> list:
    """時刻合わせ（`sync.align_segments`）が外した字幕 `gone` に、欠落として合格させないか（`blocking`）を
    付ける。相づちだけの字幕（焼き込まない）・前後の字幕の言葉を繰り返しただけの字幕（相手の言葉をなぞった
    「オリンピック はい」）・4字に満たない短い声（`sync.lost_content`）と、カット点のそばでカットで声が消えた
    言葉（理由 `cut`）は欠落と数えない。ただし同じ行の字幕は出ているのに外れた短い声（`line_shown`）は、
    4字に満たなくても欠落と数える（58回目の 37分13秒「あやかりたいと思います」の後の「私も」）。
    rows は焼き込んだ字幕。
    """
    try:
        from subtitle_engine import sync
    except ImportError:
        from backend.subtitle_engine import sync  # type: ignore[no-redef]
    out = []
    for g in gone:
        if not isinstance(g, dict):
            continue
        t0, t1 = float(g.get("start", 0)), float(g.get("end", 0))
        near = "".join(str(r.get("text") or "") for r in rows
                       if isinstance(r, dict) and float(r.get("end", 0)) >= t0 - sync.LOST_ECHO_SEC
                       and float(r.get("start", 0)) <= t1 + sync.LOST_ECHO_SEC)
        content = sync.lost_content(g.get("text"), near)
        out.append(dict(g, blocking=g.get("reason") != "cut"
                        and (len(content) >= sync.LOST_MIN_CHARS or bool(g.get("line_shown") and content))))
    return out


class SubtitleCoverageCheck(QualityCheckPlugin):
    """字幕の欠落チェック — 喋っているのに字幕が無い・極端に薄い区間（2026-10-06 ユーザー指摘）。

    Gemini の起こしが約 30 秒の発話を落とし、字幕の無い区間を SmartCut が
    動画から消していた。それでも 86 点が出た（欠落を数える項目が無かった）。

    2つの時間軸で見る:
    - **素材**（`ctx.video_path` と字幕の `sourceStart/sourceEnd`）— 起こし漏れ。
      漏れた発話はカットで消えるので、出力だけ見ても分からない
    - **出力**（`ctx.preview_path` と横置きの字幕 JSON）— 焼き込んだ字幕の抜け

    欠落があれば `blocking` を立てる。**点数に関わらず合格させない**（quality_gate_worker）。
    """
    name = "subtitle_coverage_check"
    category = "core"

    def analyze(self, ctx, template_config=None):
        try:
            from subtitle_engine import coverage
        except ImportError:
            from backend.subtitle_engine import coverage  # type: ignore[no-redef]

        checks, gone = [], []
        # 文字起こしで「音はあるが発話ではない」と確認した区間（書いている場面・BGM）
        quiet = [tuple(q) for q in (getattr(ctx, "verified_quiet", None) or [])]
        segments = getattr(ctx, "segments", None) or []
        video = getattr(ctx, "video_path", None)
        if segments and video and Path(str(video)).exists():
            checks.append(("素材", str(video), segments, "sourceStart", "sourceEnd", quiet))
        preview = getattr(ctx, "preview_path", None)
        if preview and Path(str(preview)).exists():
            try:
                from smart_cut_engine import subtitle_sidecar_path
            except ImportError:
                from backend.smart_cut_engine import subtitle_sidecar_path  # type: ignore[no-redef]
            side = subtitle_sidecar_path(preview)
            if side.exists():
                try:
                    data = json.loads(side.read_text(encoding="utf-8"))
                    rows = data.get("segments", []) if isinstance(data, dict) else data
                    ranges = data.get("ranges", []) if isinstance(data, dict) else []
                    gone = (data.get("gone") or []) if isinstance(data, dict) else []
                    checks.append(("出力", str(preview), rows, "start", "end",
                                   coverage.map_to_output(quiet, ranges)))
                except (OSError, ValueError) as e:
                    logger.warning(f"字幕の横置き JSON を読めません: {e}")
        if not checks:
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "素材・出力と字幕の組が揃いません"}

        cache = getattr(ctx, "_coverage_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            try:
                ctx._coverage_cache = cache
            except AttributeError:
                pass
        feedback, reports, blocking = [], {}, False
        for label, media, segs, sk, ek, exclude in checks:
            key = (label, media, len(segs), len(exclude))
            try:
                if key not in cache:
                    keyed = [s if s.get(sk) is not None else {**s, sk: s.get("start"), ek: s.get("end")}
                             for s in segs if isinstance(s, dict)]
                    # 文字の薄さは見ない（整形でフィラー・相づちを外すと減るのが正しい）。
                    # 薄さは文字起こしの段階の測定（ctx.transcript_coverage）で見る
                    cache[key] = coverage.check_media(media, keyed, start_key=sk, end_key=ek,
                                                      exclude=exclude, check_sparse=False)
                rep = cache[key]
            except Exception as e:  # ffmpeg が無い・読めない
                return {"deductions": 0, "feedback": [], "checked": False,
                        "skip_reason": f"発話区間を測れません: {e}"}
            reports[label] = rep.to_dict()
            if rep.has_gaps:
                blocking = True
                feedback.append(f"⛔ 字幕の欠落（{label}）: {rep.summary()}")
            if label == "素材" and rep.excluded:
                feedback.append("⚠ 発話が少ない区間（2回起こしても文字が出ない・人が確認）: "
                                + ", ".join(coverage._mmss(a) for a, _ in rep.excluded[:6]))
        # 点は品質ゲート側で合格点の下に抑える。ここで大きく引くと他の項目の良し悪しが読めなくなる
        tx = getattr(ctx, "transcript_coverage", None)
        if isinstance(tx, dict):
            reports["文字起こし"] = tx
            if tx.get("has_gaps"):
                blocking = True
                feedback.append(
                    f"⛔ 字幕の欠落（文字起こし）: 覆われていない発話 {tx.get('uncovered_sec', 0):.0f}秒・"
                    f"文字が薄い区間 " + (", ".join(coverage._mmss(w["start"]) for w in tx.get("sparse", [])[:6]) or "なし"))
        # 校閲（AI）が落ちた字幕は誤変換が残る（2026-10-06「読んで」「初会」）。合格させない
        unproofed = getattr(ctx, "proofread_failed_ranges", None) or []
        if unproofed:
            blocking = True
            feedback.append(f"⛔ 未校閲の字幕あり: AI校閲の失敗 {len(unproofed)}か所"
                            f"（{sum(b - a for a, b in unproofed)}行）")
        # 時刻合わせが外した字幕（置き場所が無い・読めないほど短い）。声の切れ端が 0.5 秒に満たないと、
        # 発話区間との突き合わせでは欠落に見えない（50回目の 11分52秒「エピソードなんですか？」で 91 点）
        if gone:
            out_rows = next((c[2] for c in checks if c[0] == "出力"), [])
            lost = _lost_lines(gone, out_rows)
            reports["外した字幕"] = lost
            hard = [g for g in lost if g["blocking"]]
            if hard:
                blocking = True
                feedback.append(f"⛔ 字幕にしなかった発話（時刻合わせで外れた）{len(hard)}行: " + "・".join(
                    f"{coverage._mmss(float(g['start']))}「{str(g['text']).replace(chr(10), '　')}」"
                    for g in hard[:6]))
        deductions = 10 if blocking else 0
        # 字幕の出だしが話し始めに合っているか（2026-10-06 ユーザー指摘「言葉より先に出すぎる」）
        timing = None
        out = next((c for c in checks if c[0] == "出力"), None)
        if out is not None:
            try:
                try:
                    from subtitle_engine import sync
                except ImportError:
                    from backend.subtitle_engine import sync  # type: ignore[no-redef]
                skey = ("sync", out[1])
                if skey not in cache:
                    cache[skey] = sync.speech_map(out[1])
                timing = sync.measure_sync(out[2], cache[skey])
                # 一瞬で消える字幕（読めない）。校閲の行ずれ・時刻の潰れで出る（2026-10-06 実走）
                try:
                    from subtitle_engine.text_formatter import is_standalone_omittable, _omit_words
                    aizuchi = _omit_words("omit_standalone_words")
                except ImportError:
                    is_standalone_omittable, aizuchi = None, []
                # 相づちだけの字幕は焼き込まないので数えない
                flashes = [r for r in out[2] if isinstance(r, dict) and r.get("text")
                           and float(r.get("end", 0)) - float(r.get("start", 0)) < FLASH_SEC
                           and not (aizuchi and is_standalone_omittable(r["text"], aizuchi))]
                timing["flash"] = len(flashes)
                if flashes:
                    deductions += 3
                    feedback.append(f"⚠ 一瞬で消える字幕（{FLASH_SEC}秒未満）: {len(flashes)}枚 — "
                                    + ", ".join(coverage._mmss(float(r['start'])) for r in flashes[:6]))
                if timing["off_ratio"] > SYNC_OFF_RATIO_MAX:
                    deductions += 3
                    feedback.append(
                        f"⚠ 字幕の出だしが話し始めとずれている: 間の後 {timing['checked']}か所のうち"
                        f"早すぎ {timing['early']}・遅すぎ {timing['late']}")
            except Exception as e:  # 測れなくても欠落の判定は返す
                logger.warning(f"字幕の出だしのずれを測れません: {e}")
        return {"deductions": deductions, "feedback": feedback, "blocking": blocking,
                "coverage": reports, "timing": timing}


def _output_silences(ctx, longer_than: float) -> list[tuple[float, float]] | None:
    """出力（`ctx.preview_path`）の音で、longer_than 秒より長く、動作の場面（`cut_plan` の
    `scene_min_sec`）より短い無音（出力の秒の (始まり, 長さ)）。音を測れなければ None。

    話し始め・話し終わりは字幕の時刻合わせと同じもの（`sync.speech_map`）を使い、字幕の検査の
    控え（`ctx._coverage_cache`）があればそれを読む。"""
    preview = getattr(ctx, "preview_path", None)
    if not isinstance(preview, (str, Path)) or not preview or not Path(preview).exists():
        return None
    try:
        try:
            from subtitle_engine import sync
            from cut_plan import DEFAULT_CUT_RULES, cut_rules
        except ImportError:
            from backend.subtitle_engine import sync  # type: ignore[no-redef]
            from backend.cut_plan import DEFAULT_CUT_RULES, cut_rules  # type: ignore[no-redef]
        cache = getattr(ctx, "_coverage_cache", None)
        key = ("sync", str(preview))
        if isinstance(cache, dict) and key in cache:
            speech = cache[key]
        else:
            speech = sync.speech_map(str(preview))
            if isinstance(cache, dict):
                cache[key] = speech
        scene = float(cut_rules().get("scene_min_sec", DEFAULT_CUT_RULES["scene_min_sec"]))
    except Exception as e:  # noqa: BLE001 — ffmpeg が無い・読めない。字幕のすき間で数える
        logger.warning(f"出力の無音を測れません（字幕のすき間で数えます）: {e}")
        return None
    out = []
    for i in range(1, min(len(speech.onsets), len(speech.offsets))):
        a, b = float(speech.offsets[i - 1]), float(speech.onsets[i])
        if longer_than < b - a < scene:
            out.append((a, round(b - a, 2)))
    return out


class DeadAirCheck(QualityCheckPlugin):
    """無音区間チェック（dead_air_max_seconds）"""
    name = "dead_air_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            dead_air_max = template_config.get_engagement_rules().get("dead_air_max_seconds", 2.0)
        else:
            tmpl_id = "業界標準"
            dead_air_max = 3.0  # 通常動画の許容値: 3秒
        count = 0
        where = ""
        silences = _output_silences(ctx, dead_air_max)
        if silences is not None:
            # **出力の音で測る**（2026-10-18）。字幕のすき間で数えると、焼き込まない相づち（「はい」）の
            # 所や、残すと決めた字を書く場面まで無音に数えた（raw 4本で字幕のすき間 9か所・音の無音 2か所で、
            # どちらも字を書く場面）。だれも話さない長い所（`cut_plan` の `scene_min_sec` 以上）は動作の
            # 場面なので数えない
            count = len(silences)
            where = "（" + ", ".join(f"{int(a) // 60}:{int(a) % 60:02d}" for a, _ in silences[:6]) + "）"
        else:
            for i in range(1, len(ctx.segments)):
                gap = ctx.segments[i].get("start", 0) - ctx.segments[i - 1].get("end", 0)
                if gap > dead_air_max:
                    count += 1
        
        if count > 5:
            deductions = 10
            feedback.append(
                f"🔇 [{tmpl_id}] 無音区間超過: {count}箇所が"
                f"基準({dead_air_max}秒)を超過{where}")
        elif count > 0:
            deductions = 3
            feedback.append(f"⚠ [{tmpl_id}] 無音区間注意: {count}箇所{where}")
        
        return {"deductions": deductions, "feedback": feedback}


class SubtitleDensityCheck(QualityCheckPlugin):
    """字幕密度チェック（dopamine_interval_seconds）"""
    name = "subtitle_density_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments or len(ctx.segments) < 2:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントが2件未満です"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            interval = template_config.get_engagement_rules().get("dopamine_interval_seconds", 10)
        else:
            tmpl_id = "業界標準"
            interval = 10  # エンゲージメント基準: 10秒間隔
        total_dur = ctx.segments[-1].get("end", 0) - ctx.segments[0].get("start", 0)
        
        if total_dur > 0:
            avg = total_dur / len(ctx.segments)
            if avg > interval * 2:
                deductions = 5
                feedback.append(
                    f"⚡ [{tmpl_id}] 字幕密度不足: 平均間隔"
                    f"{avg:.1f}秒（基準: {interval}秒ごと）")
        
        return {"deductions": deductions, "feedback": feedback}


class HookStrengthCheck(QualityCheckPlugin):
    """フック強度スコア（フェーズ1: 100点必達）"""
    name = "hook_strength_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            thresholds = template_config.get_hook_strength_thresholds()
        else:
            tmpl_id = "業界標準"
            thresholds = {
                "hook_window_seconds": 5,
                "score_weights": {"has_speech": 40, "speech_density": 30, "no_dead_air": 30},
            }
        hook_window = thresholds["hook_window_seconds"]
        weights = thresholds["score_weights"]
        
        # フックウィンドウ内のセグメントを収集
        hook_segments = [
            s for s in ctx.segments
            if s.get("start", 0) < hook_window
        ]
        
        hook_score = 0
        
        # フック内に発話があるか
        if hook_segments:
            hook_score += weights["has_speech"]
            
            # 発話密度（フック内の文字数/フック時間）
            total_chars = sum(len(s.get("text", "")) for s in hook_segments)
            density = total_chars / max(hook_window, 1)
            if density >= 2:
                hook_score += weights["speech_density"]
            elif density >= 1:
                hook_score += weights["speech_density"] * 0.5
            
            # 無音なしか
            has_dead_air = False
            if hook_segments[0].get("start", 0) > 1.0:
                has_dead_air = True
            if not has_dead_air:
                hook_score += weights["no_dead_air"]
        
        # フック強度が低い場合に減点
        if hook_score < 50:
            deductions = 10
            feedback.append(
                f"🎯 [{tmpl_id}] フック強度不足: {hook_score}/100点")
        elif hook_score < 70:
            deductions = 5
            feedback.append(
                f"⚠ [{tmpl_id}] フック強度やや弱い: {hook_score}/100点")
        
        return {
            "deductions": deductions,
            "feedback": feedback,
            "details": {"hook_score": hook_score},
        }


class RetentionPredictionCheck(QualityCheckPlugin):
    """維持率予測チェック（フェーズ1: 100点必達）"""
    name = "retention_prediction_check"
    category = "template"
    
    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []
        
        if not ctx.segments or len(ctx.segments) < 5:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントが5件未満です"}
        
        if template_config and template_config.is_active:
            tmpl_id = template_config.template_id or "default"
            config = template_config.get_retention_prediction_config()
        else:
            tmpl_id = "業界標準"
            config = {
                "target_retention_percent": 40,
                "dead_air_max": 3.0,
                "scoring": {
                    "segment_density_weight": 0.3,
                    "hook_strength_weight": 0.25,
                    "dead_air_penalty_weight": 0.25,
                    "pacing_consistency_weight": 0.2,
                },
            }
        target = config["target_retention_percent"]
        weights = config["scoring"]
        
        total_dur = ctx.segments[-1].get("end", 0) - ctx.segments[0].get("start", 0)
        if total_dur <= 0:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "尺を測れません（開始と終了が同じ）"}
        
        # 字幕密度スコア（0-100）
        avg_interval = total_dur / len(ctx.segments)
        density_score = min(100, max(0, 100 - (avg_interval - 3) * 10))
        
        # 無音ペナルティ（0-100、100=無音なし）
        dead_air_max = config["dead_air_max"]
        dead_airs = 0
        for i in range(1, len(ctx.segments)):
            gap = ctx.segments[i].get("start", 0) - ctx.segments[i - 1].get("end", 0)
            if gap > dead_air_max:
                dead_airs += 1
        dead_air_score = max(0, 100 - dead_airs * 15)
        
        # ペーシング一貫性（0-100）
        durations = [
            s.get("end", 0) - s.get("start", 0)
            for s in ctx.segments if (s.get("end", 0) - s.get("start", 0)) > 0
        ]
        # **測れなかったペーシングを定数 50 で埋めない**（R1.5-C4・19周目）。
        # ここは `except` と `else` の両方で `pacing_score = 50` に落ちていた。
        # 50 は実際に取りうる点なので、**実測した 50 と測れなかった 50 が
        # 区別できない**。測れなければ `None` にして、下で予測ごと止める。
        pacing_score = None
        if durations:
            import statistics
            try:
                cv = statistics.stdev(durations) / statistics.mean(durations)
                pacing_score = max(0, 100 - cv * 50)
            except (statistics.StatisticsError, ZeroDivisionError):
                pacing_score = None

        # **フック強度を定数 70 で埋めない**（R1.5-C4・19周目）。
        # ここは `+ 70 * weights["hook_strength_weight"]` と書きながら
        # コメントに「フック強度はHookStrengthCheckから」と付けてあった。
        # **一度も参照しておらず、予測維持率の 25% は捏造だった。**
        # `HookStrengthCheck` は `PLUGIN_REGISTRY` でこのプラグインより前に
        # 走るので、`run_all_plugins` が積んだ結果から実測値を引く。
        これまでの結果 = getattr(ctx, "_quality_plugin_results", None) or {}
        hook_score = (
            (これまでの結果.get("hook_strength_check") or {})
            .get("details", {})
            .get("hook_score")
        )
        if not isinstance(hook_score, (int, float)) or isinstance(hook_score, bool):
            hook_score = None

        # **どれか1つでも測れていなければ予測を名乗らない。**
        # 予測維持率は C4 が名指しする「retention 分析」そのもので、
        # 捏造した成分が混ざった数字は実測と区別できなくなる。
        測れなかった = [
            名 for 名, 値 in (("pacing_consistency", pacing_score),
                            ("hook_strength", hook_score))
            if 値 is None
        ]
        if 測れなかった:
            feedback.append(
                f"⚠️ [{tmpl_id}] 維持率予測を出せません（{', '.join(測れなかった)} を測れていません）。"
                "**予測は行われていません。**"
            )
            return {
                "deductions": 0,
                "feedback": feedback,
                "checked": False,
                "skip_reason": f"未計測: {', '.join(測れなかった)}",
                "details": {
                    "predicted_retention": None,
                    "density_score": density_score,
                    "dead_air_score": dead_air_score,
                    "pacing_score": pacing_score,
                    "hook_score": hook_score,
                    "unmeasured": 測れなかった,
                },
            }

        # 加重平均で予測維持率を算出（全成分が実測）
        predicted = (
            density_score * weights["segment_density_weight"]
            + hook_score * weights["hook_strength_weight"]
            + dead_air_score * weights["dead_air_penalty_weight"]
            + pacing_score * weights["pacing_consistency_weight"]
        )
        predicted = round(predicted, 1)

        if predicted < target * 0.7:
            deductions = 10
            feedback.append(
                f"📉 [{tmpl_id}] 維持率予測: {predicted}%（目標: {target}%）— 大幅改善が必要")
        elif predicted < target:
            deductions = 5
            feedback.append(
                f"📊 [{tmpl_id}] 維持率予測: {predicted}%（目標: {target}%）— 改善推奨")

        return {
            "deductions": deductions,
            "feedback": feedback,
            "checked": True,
            "details": {
                "predicted_retention": predicted,
                "density_score": density_score,
                "dead_air_score": dead_air_score,
                "pacing_score": round(pacing_score, 1),
                "hook_score": hook_score,
            },
        }


# ============================================================
# 放送品質プラグイン（HR-5: テレビ局放送技術部基準）
# ============================================================

class LoudnessCheck(QualityCheckPlugin):
    """ラウドネス正規化チェック（-24〜-16 LUFS放送基準）"""
    name = "loudness_check"
    category = "broadcast"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []

        if not ctx.preview_path or not Path(ctx.preview_path).exists():
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "プレビュー動画がありません"}

        try:
            from video_editor_engine import video_editor
            ffmpeg = video_editor.ffmpeg
            # FFmpegのloudnormで実測（2パス分析）
            # 映像は読まない。読むと1時間の動画で60秒を超え、測れないまま「合格」になっていた
            cmd = [
                "-i", ctx.preview_path, "-vn",
                "-af", "loudnorm=print_format=json",
                "-f", "null", "-"
            ]
            success, output = ffmpeg.run_command(cmd, timeout=600)
            if not success or '"input_i"' not in (output or ""):
                checked = False
            if success and output:
                import json as _json
                # loudnorm JSONを抽出
                for line in output.split("\n"):
                    if '"input_i"' in line:
                        try:
                            start_idx = output.index("{", output.index('"input_i"') - 50)
                            end_idx = output.index("}", start_idx) + 1
                            data = _json.loads(output[start_idx:end_idx])
                            lufs = float(data.get("input_i", -99))
                            if lufs < -24:
                                deductions = 10
                                feedback.append(f"📡 音量が小さすぎる: {lufs:.1f} LUFS (基準: -24〜-16)")
                            elif lufs > -14:
                                deductions = 10
                                feedback.append(f"📡 音量が大きすぎる: {lufs:.1f} LUFS (基準: -24〜-16)")
                        except (ValueError, _json.JSONDecodeError):
                            pass
                            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
                        break
        except (ImportError, FileNotFoundError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as e:
            logger.warning(f"Loudness check failed or skipped: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）

        return {"deductions": deductions, "feedback": feedback, "checked": checked}


class ResolutionCheck(QualityCheckPlugin):
    """解像度・フレームレートチェック（放送品質: 1080p 30fps以上）"""
    name = "resolution_check"
    category = "broadcast"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []

        if not ctx.preview_path or not Path(ctx.preview_path).exists():
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "プレビュー動画がありません"}

        try:
            from video_editor_engine import video_editor
            ffmpeg = video_editor.ffmpeg
            info = ffmpeg.get_video_info(Path(ctx.preview_path))
            if info:
                width = info.get("width", 0)
                height = info.get("height", 0)
                if height < 720:
                    deductions = 15
                    feedback.append(f"📡 解像度不足: {width}x{height} (最低720p必須)")
                elif height < 1080:
                    deductions = 5
                    feedback.append(f"📡 解像度注意: {width}x{height} (1080p推奨)")
        except (ImportError, FileNotFoundError, subprocess.SubprocessError, KeyError, ValueError) as e:
            logger.warning(f"Resolution check failed or skipped: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）

        return {"deductions": deductions, "feedback": feedback, "checked": checked}


class CodecCheck(QualityCheckPlugin):
    """コーデック妥当性チェック（H.264/H.265 + AAC）"""
    name = "codec_check"
    category = "broadcast"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []

        if not ctx.preview_path or not Path(ctx.preview_path).exists():
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "プレビュー動画がありません"}

        try:
            from video_editor_engine import video_editor
            ffmpeg = video_editor.ffmpeg
            info = ffmpeg.get_video_info(Path(ctx.preview_path))
            if info:
                vcodec = info.get("video_codec", "").lower()
                acodec = info.get("audio_codec", "").lower()
                if vcodec and vcodec not in ["h264", "hevc", "h265", "av1"]:
                    deductions = 5
                    feedback.append(f"📡 映像コーデック注意: {vcodec} (H.264/H.265推奨)")
                if acodec and acodec not in ["aac", "opus", "mp3"]:
                    deductions += 5
                    feedback.append(f"📡 音声コーデック注意: {acodec} (AAC推奨)")
        except (ImportError, FileNotFoundError, subprocess.SubprocessError, KeyError, ValueError) as e:
            logger.warning(f"Codec check failed or skipped: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）

        return {"deductions": deductions, "feedback": feedback, "checked": checked}


# ============================================================
# YouTube最適化プラグイン（HR-5: YouTuber基準）
# ============================================================

class ChapterCoverageCheck(QualityCheckPlugin):
    """チャプター網羅性チェック（10分超動画はチャプター必須）"""
    name = "chapter_coverage_check"
    category = "youtube"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments or len(ctx.segments) < 5:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントが5件未満です"}

        total_dur = ctx.segments[-1].get("end", 0)
        if total_dur > 600:  # 10分超
            # セグメント間のギャップで自然なチャプター区切りがあるか推定
            chapter_breaks = 0
            for i in range(1, len(ctx.segments)):
                gap = ctx.segments[i].get("start", 0) - ctx.segments[i - 1].get("end", 0)
                if gap > 3.0:
                    chapter_breaks += 1

            expected_chapters = max(3, int(total_dur / 300))  # 5分ごとに1チャプター
            if chapter_breaks < expected_chapters * 0.5:
                deductions = 5
                feedback.append(
                    f"▶ チャプター候補不足: {chapter_breaks}箇所 "
                    f"(推奨: {expected_chapters}以上)")

        return {"deductions": deductions, "feedback": feedback}


class ShortsReadyCheck(QualityCheckPlugin):
    """Shorts切り出し適性チェック（ハイライトシーンの有無）"""
    name = "shorts_ready_check"
    category = "youtube"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントがありません"}

        # 感嘆詞・ハイライトワードを含むセグメントをカウント
        highlight_words = ["！", "!?", "すごい", "やばい", "衝撃", "最高", "神", "マジ"]
        highlight_count = 0
        for s in ctx.segments:
            text = s.get("text", "")
            if any(w in text for w in highlight_words):
                highlight_count += 1

        if highlight_count == 0:
            deductions = 3
            feedback.append("▶ Shorts候補ゼロ: ハイライトワードが未検出 (手動選定を推奨)")

        return {
            "deductions": deductions,
            "feedback": feedback,
            "details": {"highlight_count": highlight_count},
        }


class CTRReadyCheck(QualityCheckPlugin):
    """CTR最適化準備チェック（タイトル・サムネイル生成可否）"""
    name = "ctr_ready_check"
    category = "youtube"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments or len(ctx.segments) < 3:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "字幕セグメントが3件未満です"}

        # 冒頭セグメントからフックテキストが抽出可能か
        hook_text = " ".join(s.get("text", "") for s in ctx.segments[:5])
        if len(hook_text) < 20:
            deductions = 3
            feedback.append("▶ CTR最適化困難: 冒頭テキストが短すぎる (20文字未満)")

        return {"deductions": deductions, "feedback": feedback}


# ============================================================
# 商用品質プラグイン（Phase 1: お金を取れるレベルの品質担保）
# ============================================================

class AudioPresenceCheck(QualityCheckPlugin):
    """音声トラック存在確認 — 無音動画を排除"""
    name = "audio_presence_check"
    category = "core"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []

        if not ctx.preview_path or not Path(ctx.preview_path).exists():
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "プレビュー動画がありません"}

        try:
            from video_editor_engine import video_editor
            ffmpeg = video_editor.ffmpeg
            info = ffmpeg.get_video_info(Path(ctx.preview_path))
            if info:
                has_audio = info.get("audio_codec") not in (None, "", "none")
                if not has_audio:
                    deductions = 20
                    feedback.append("🔇 音声トラックが存在しない — 動画として不完全")
        except (ImportError, FileNotFoundError, subprocess.SubprocessError, KeyError, ValueError) as e:
            logger.warning(f"Audio presence check failed or skipped: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）

        return {"deductions": deductions, "feedback": feedback, "checked": checked}


class BitrateCheck(QualityCheckPlugin):
    """映像ビットレートチェック（商用品質: 2Mbps以上）"""
    name = "bitrate_check"
    category = "broadcast"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []

        if not ctx.preview_path or not Path(ctx.preview_path).exists():
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "プレビュー動画がありません"}

        try:
            file_size = Path(ctx.preview_path).stat().st_size
            # セグメントからおおよその尺を推定
            duration = 0
            if ctx.segments and len(ctx.segments) > 0:
                duration = ctx.segments[-1].get("end", 0) - ctx.segments[0].get("start", 0)
            if duration <= 0:
                # FFprobeでdurationを取得
                try:
                    from video_editor_engine import video_editor
                    info = video_editor.ffmpeg.get_video_info(Path(ctx.preview_path))
                    duration = info.get("duration", 0) if info else 0
                except (ImportError, FileNotFoundError, subprocess.SubprocessError, KeyError, ValueError):
                    pass
                    checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
                except Exception as e:
                    try:
                        from agents.memory.technical_debt import TechnicalDebtStore
                        store = TechnicalDebtStore()
                        store.register_debt(
                            category="ACCEPTED_SAFETY",
                            file_path="quality_gate_plugins.py",
                            line_number=788,
                            pattern="except Exception as e: in BitrateCheck",
                            cause_pattern="DP-01",
                            fix_pattern="Specific exception handling or error logging conversion",
                            registered_by="subagent-bug-hunter",
                            notes=f"FFprobe extraction generic exception: {e}",
                        )
                    except Exception as tdr_err:
                        logger.error(f"Failed to register TDR debt: {tdr_err}")
                        checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
                    checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
            
            if duration > 0:
                bitrate_mbps = (file_size * 8) / duration / 1_000_000
                if bitrate_mbps < 0.5:
                    deductions = 10
                    feedback.append(f"📡 ビットレート不足: {bitrate_mbps:.1f}Mbps (最低0.5Mbps)")
                elif bitrate_mbps < 1.0:
                    deductions = 3
                    feedback.append(f"📡 ビットレート注意: {bitrate_mbps:.1f}Mbps (プレビュー品質)")
        except (OSError, ZeroDivisionError, TypeError, ValueError) as e:
            logger.warning(f"Bitrate check failed or skipped: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）

        return {"deductions": deductions, "feedback": feedback, "checked": checked}


class DurationSanityCheck(QualityCheckPlugin):
    """出力尺の整合性チェック — SmartCutによる大幅な尺変動を検出"""
    name = "duration_sanity_check"
    category = "core"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments or not ctx.selected_segments:
            # **検査していないことを名乗る**（R1.5-C4・案D 掃引）。
            # `checked` を落とすと集計側 `if result.get("checked") is False:` を
            # すり抜け、**「検査して減点0」と同じ扱い**になる。
            return {"deductions": 0, "feedback": [], "checked": False,
                    "skip_reason": "セグメントが選択されていません"}

        # 元の尺 vs 選択後の尺
        original_dur = ctx.segments[-1].get("end", 0) - ctx.segments[0].get("start", 0)
        
        selected_dur = sum(
            s.get("end", 0) - s.get("start", 0) for s in ctx.selected_segments
        )

        if original_dur > 0 and selected_dur > 0:
            ratio = selected_dur / original_dur
            if ratio < 0.1:  # 元素材の10%未満 → 過度なカット
                deductions = 15
                feedback.append(
                    f"⚠ 出力尺が元素材の{ratio:.0%}しかない "
                    f"({selected_dur:.0f}秒 / {original_dur:.0f}秒)")
            elif ratio < 0.3:
                deductions = 5
                feedback.append(
                    f"📐 出力尺注意: 元素材の{ratio:.0%} "
                    f"({selected_dur:.0f}秒 / {original_dur:.0f}秒)")

        return {"deductions": deductions, "feedback": feedback}


class MetadataCompletenessCheck(QualityCheckPlugin):
    """メタデータ網羅性チェック（憲法§23準拠）"""
    name = "metadata_completeness_check"
    category = "youtube"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        metadata = ctx.metadata if hasattr(ctx, 'metadata') else {}
        if not metadata:
            deductions = 10
            feedback.append("▶ メタデータ未生成 — YouTube最適化が完全に欠如")
            return {"deductions": deductions, "feedback": feedback}

        # §23.4: タイトル候補5案
        titles = metadata.get("titles", [])
        if len(titles) < 1:
            deductions += 5
            feedback.append("▶ タイトル候補なし (§23.4: 5案推奨)")
        elif len(titles) < 3:
            deductions += 2
            feedback.append(f"▶ タイトル候補不足: {len(titles)}案 (§23.4: 5案推奨)")

        # §23.4: タグ15-20個
        tags = metadata.get("tags", [])
        if len(tags) < 5:
            deductions += 3
            feedback.append(f"▶ タグ不足: {len(tags)}個 (§23.4: 15-20個推奨)")
        elif len(tags) < 15:
            deductions += 1
            feedback.append(f"▶ タグ改善余地: {len(tags)}個 (§23.4: 15-20個推奨)")

        # 説明文
        description = metadata.get("description", "")
        if len(description) < 50:
            deductions += 3
            feedback.append("▶ 説明文不足 (100文字以上推奨)")

        return {"deductions": deductions, "feedback": feedback}


class ThumbnailQualityCheck(QualityCheckPlugin):
    """サムネイル品質チェック (解像度, アスペクト比, ファイルサイズ, 破損確認)"""
    name = "thumbnail_quality_check"
    category = "youtube"
    capability = "thumbnail"

    def analyze(self, ctx, template_config=None):
        # **検査そのものができたか**（R1.5-C4・19周目 CE-1）。
        # 下の except は例外を握り潰して「減点0」を返すので、
        # これが無いと「検査していない」が「検査して問題なし」に化ける。
        checked = True
        deductions = 0
        feedback = []
        
        # 1. パスの取得
        thumb_path = getattr(ctx, "thumbnail_path", None)
        if not thumb_path and hasattr(ctx, "metadata") and isinstance(ctx.metadata, dict):
            thumb_path = ctx.metadata.get("thumbnail_path")
            
        if not thumb_path:
            deductions = 15
            feedback.append("▶ サムネイルパスが設定されていません")
            return {"deductions": deductions, "feedback": feedback}
            
        path = Path(thumb_path)
        if not path.exists():
            deductions = 15
            feedback.append(f"▶ サムネイルファイルが存在しません: {path.name}")
            return {"deductions": deductions, "feedback": feedback}
            
        # 2. ファイルサイズチェック (4MB制限)
        size_bytes = path.stat().st_size
        if size_bytes >= 4 * 1024 * 1024:
            deductions += 25
            feedback.append(f"▶ サムネイルファイルサイズが4MBを超えています: {size_bytes / (1024*1024):.2f}MB")
            
        # 3. Pillowでのロード・破損チェック・解像度・アスペクト比
        from PIL import Image
        try:
            with Image.open(path) as img:
                # 簡易検証
                img.verify()
        except (ImportError, OSError, ValueError, SyntaxError) as e:
            deductions += 25
            feedback.append(f"▶ サムネイル画像が破損しているか、無効なフォーマットです: {e}")
            return {"deductions": deductions, "feedback": feedback}
            
        try:
            with Image.open(path) as img:
                # 完全なロードによる破損検出
                img.load()
                width, height = img.size
                
                # 解解像度チェック
                if width < 1280 or height < 720:
                    deductions += 20
                    feedback.append(f"▶ 解像度が 1280x720 未満です: {width}x{height}")
                    
                # アスペクト比チェック
                aspect_ratio = width / height
                target_ratio = 16.0 / 9.0
                if abs(aspect_ratio - target_ratio) > 0.01:
                    deductions += 15
                    feedback.append(f"▶ アスペクト比が 16:9 ではありません: {aspect_ratio:.3f}")
        except (ImportError, OSError, ValueError, SyntaxError) as e:
            deductions += 25
            feedback.append(f"▶ サムネイル画像のロード中にエラーが発生しました: {e}")
            checked = False  # 検査できなかった（R1.5-C4・19周目 CE-1）
            
        if deductions == 0:
            feedback.append("✅ サムネイル品質検証合格 (1280x720以上, 16:9, 4MB未満)")
            
        return {"deductions": deductions, "feedback": feedback, "checked": checked}


# ============================================================
# 安定稼働プラグイン（stability: パイプラインの信頼性）
# ============================================================

class PipelineCompletionCheck(QualityCheckPlugin):
    """パイプライン完走チェック — 全ステージが正常終了したか"""
    name = "pipeline_completion_check"
    category = "stability"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        # 必須成果物の存在チェック（品質ゲートはプレビュー生成前に実行される）
        has_thumb_path = bool(getattr(ctx, 'thumbnail_path', None) or (hasattr(ctx, 'metadata') and isinstance(ctx.metadata, dict) and ctx.metadata.get('thumbnail_path')))
        declared = set(getattr(ctx, "declared_gaps", set()) or set())
        checks = [
            (bool(ctx.segments and len(ctx.segments) > 0), "セグメント（文字起こし）", 15, None),
            (bool(getattr(ctx, 'selected_segments', None)), "SmartCut結果", 5, None),
            (bool(ctx.metadata), "メタデータ", 5, None),
            # **台帳に載っている能力はここでも数えない**（R1.5・2026-08-27）
            (has_thumb_path, "サムネイル設定", 5, "thumbnail"),
        ]

        for ok, label, pts, capability in checks:
            if capability and capability in declared:
                continue
            if not ok:
                deductions += pts
                feedback.append(f"🔴 {label}が未生成 — パイプライン中断の可能性")

        # **工程の成否そのものを見る**（D-42）。以前の材料は成果物の有無だけで、工程が落ちても
        # 既定の出力で埋まっていれば「全ステージ正常完走」と出ていた（AI なしの実走で stability 100）。
        # 同じ工程が何度か走ったときは最後の試行が答え。品質ゲート自身の結果は数えない
        last: dict = {}
        for r in getattr(ctx, "stage_results", None) or []:
            name = getattr(r, "stage_name", None)
            if name and name != "品質チェック":   # QualityGateWorker の名前
                last[name] = bool(getattr(r, "success", False))
        failed = [n for n, ok in last.items() if not ok]
        for n in failed:
            deductions += 15
            feedback.append(f"🔴 工程が落ちています: {n}")
        skipped = [str(x) for x in (getattr(ctx, "skipped_features", None) or [])]
        if skipped:
            # 減点はしない（未実装の機能は台帳で扱う）。ただし「正常完走」とは言わない
            feedback.append(f"🟡 飛ばした機能があります: {'、'.join(skipped)}")

        if deductions == 0 and not skipped:
            if last:
                # 測ったことだけを言う。**「正常完走」は、工程の成否を見たときだけ**
                feedback.append(f"✅ 全ステージ正常完走（ここまでの {len(last)} 工程が成功・必須の成果物あり）")
            else:
                feedback.append("✅ 必須の成果物はそろっています（工程の成否は記録が無く、見ていません）")

        return {"deductions": deductions, "feedback": feedback,
                "stages_seen": len(last), "stages_failed": failed, "skipped": skipped}


class GPUHealthCheck(QualityCheckPlugin):
    """GPU処理健全性チェック — Whisperがタイムアウトなく完了したか"""
    name = "gpu_health_check"
    category = "stability"

    def analyze(self, ctx, template_config=None):
        deductions = 0
        feedback = []

        if not ctx.segments:
            deductions = 10
            feedback.append("🔴 セグメントなし — 文字起こし未完了")
            return {"deductions": deductions, "feedback": feedback}

        # セグメント数と時間カバレッジで健全性判定
        total_text = sum(len(s.get("text", "")) for s in ctx.segments)
        if total_text < 50:
            deductions = 10
            feedback.append("⚠ 文字起こし結果が極端に少ない — GPU処理異常の可能性")
        else:
            feedback.append(f"✅ GPU文字起こし正常: {len(ctx.segments)}セグメント, {total_text}文字")

        return {"deductions": deductions, "feedback": feedback}


# ============================================================
# プラグインレジストリ
# ============================================================

# 登録済みプラグイン一覧
# 全6カテゴリ（コア/テンプレート/放送品質/YouTube最適化/安定稼働/アクセシビリティ）
PLUGIN_REGISTRY: List[QualityCheckPlugin] = [
    # コア（常時実行）
    FileSizeCheck(),
    SegmentQualityCheck(),
    AIRuleCheck(),
    AudioPresenceCheck(),
    DurationSanityCheck(),
    SubtitleCoverageCheck(),
    # テンプレート基準
    SubtitleSpeedCheck(),
    SubtitleLineCheck(),
    HookCheck(),
    DeadAirCheck(),
    SubtitleDensityCheck(),
    HookStrengthCheck(),
    RetentionPredictionCheck(),
    # 放送品質
    LoudnessCheck(),
    ResolutionCheck(),
    CodecCheck(),
    BitrateCheck(),
    # YouTube最適化
    ChapterCoverageCheck(),
    ShortsReadyCheck(),
    CTRReadyCheck(),
    MetadataCompletenessCheck(),
    ThumbnailQualityCheck(),
    # 安定稼働（最重要）
    PipelineCompletionCheck(),
    GPUHealthCheck(),
]

# ━━━ カテゴリ重み付け ━━━
# 安定稼働に直結するカテゴリほど高い重みを設定
CATEGORY_WEIGHTS = {
    "stability": 2.0,    # 安定稼働: 最優先
    "core": 1.5,         # コア品質: 高優先
    "broadcast": 1.0,    # 放送品質: 標準
    "template": 0.7,     # テンプレート: やや低
    "youtube": 0.5,      # YouTube最適化: 低（安定稼働に無関係）
    "accessibility": 0.3, # アクセシビリティ: 未実装
}


def run_all_plugins(ctx: Any, template_config: Any = None,
                    categories: Optional[List[str]] = None,
                    block_mode: bool = False) -> Dict:
    """
    全登録プラグインを実行し、重み付き統合結果を返す。

    安定稼働重視スコアリング:
      - カテゴリ毎の減点にCATEGORY_WEIGHTSを適用
      - stability/coreカテゴリの満点は高く評価される
      - 基準点: 75点=安定稼働合格, 85点=商用品質
    """
    all_feedback = []
    plugin_results = {}

    # **落ちたプラグインを黙って捨てない**（R1.5-C4・19周目）。
    # 下の `except Exception` はプラグインの失敗をログに出すだけで、
    # そのプラグインの `deductions` も「そのカテゴリを検査した」という事実も
    # 丸ごと消えていた。減点方式（100点から引く）なので、
    # **検査が壊れているほどスコアが上がる。**
    # しかも `quality_gate_worker` は直後に `ctx.quality_scored = True` を立てるので、
    # 「22項目を検査した実測値」として通ってしまう。
    # 落ちたものは必ず記録して外へ出す。
    failed_plugins = []

    # カテゴリ別の減点トラッキング
    category_deductions = {}
    category_max = {}
    # **検査できなかったプラグインの数**（R1.5-C4・案D 掃引）。分母から外した分を数える
    category_skipped: dict = {}

    # **台帳に載っている「まだ無い機能」のプラグインは回さない**
    # （R1.5・2026-08-27 ユーザー決定）。本線に無い工程を減点し続けると、
    # 品質ゲートは原理的に閾値へ到達できない。
    declared = set(getattr(ctx, "declared_gaps", set()) or set())

    for plugin in PLUGIN_REGISTRY:
        if categories and plugin.category not in categories:
            continue
        if getattr(plugin, "capability", None) in declared:
            continue

        try:
            result = plugin.analyze(ctx, template_config)
            deductions = result.get("deductions", 0)
            all_feedback.extend(result.get("feedback", []))
            plugin_results[plugin.name] = result
            # **後続のプラグインが前の実測値を読めるようにする**（R1.5-C4・19周目）。
            # `RetentionPredictionCheck` は「フック強度は HookStrengthCheck から」と
            # コメントしながら**定数 70 を足していた**（＝予測維持率の 25% が捏造）。
            # レジストリ上 `HookStrengthCheck` のほうが先に走るので、ここで渡す。
            ctx._quality_plugin_results = plugin_results

            # **例外が外へ出てこなくても「検査できなかった」を拾う**
            # （R1.5-C4・19周目 CE-1）。
            # 下の `except` は **`analyze()` の外へ出た例外しか拾わない**。
            # 実際に登録されているプラグイン（Loudness / Resolution / Codec /
            # AudioPresence / Bitrate / AIRule / ThumbnailQuality）は
            # **自分の中で例外を握り潰し**、try の前で 0 に初期化した
            # `deductions` をそのまま返す。つまり ffmpeg が壊れているだけで
            # 「検査していない」が「検査して減点ゼロだった」に化け、
            # broadcast / core が 100.0「✅ 優秀」になっていた。
            # プラグイン側が `checked: False` を返したらここで同じ扱いにする。
            if result.get("checked") is False:
                failed_plugins.append({
                    "name": plugin.name,
                    "category": plugin.category,
                    "error": result.get("skip_reason") or "検査を実行できませんでした",
                })
                all_feedback.append(
                    f"⚠️ 品質チェック「{plugin.name}」を実行できませんでした。"
                    "**この項目は検査されていません。**"
                )

            cat = plugin.category
            category_deductions[cat] = category_deductions.get(cat, 0) + deductions
            # **検査できなかったプラグインを分母に入れない**（R1.5-C4・案D 掃引）。
            # 入れると「減点0 / 満点30」として数えられ、**一度も測っていない
            # カテゴリが 100.0「✅ 優秀」になる。** 早期 return（プレビューや
            # 字幕が無い）で checked=False になった分を分母から外すと、
            # 全部落ちたカテゴリは max_ded=0 → score None に落ちる。
            if result.get("checked") is False:
                category_skipped[cat] = category_skipped.get(cat, 0) + 1
            else:
                category_max[cat] = category_max.get(cat, 0) + 30
        except Exception as e:
            logger.warning(f"Plugin {plugin.name} failed: {e} (Expected safety catch)", exc_info=True)
            # **落ちた検査を記録に残す**（R1.5-C4・19周目）。
            # ここで捨てると「検査が壊れているほど高得点」になる。
            failed_plugins.append({
                "name": plugin.name,
                "category": plugin.category,
                "error": f"{type(e).__name__}: {e}",
            })
            all_feedback.append(
                f"⚠️ 品質チェック「{plugin.name}」が実行できませんでした"
                f"（{type(e).__name__}）。**この項目は検査されていません。**"
            )

    # ━━━ 重み付きスコア算出 ━━━
    # 100点から重み付き減点を引く
    # 重みの意味: stability(×2.0)の10点減点 = 20点分のインパクト
    #            youtube(×0.5)の10点減点 = 5点分のインパクト
    #
    # FIX-7A: テンプレート未設定時は template 重みを 0.3 に引き下げ
    # （テンプレート設定済みなら通常の 0.7 を維持）
    effective_weights = dict(CATEGORY_WEIGHTS)
    if template_config is None or not getattr(template_config, 'is_active', False):
        effective_weights["template"] = 0.3
        logger.debug("FIX-7A: テンプレート未設定 → template重み 0.7→0.3")

    weighted_deductions = 0
    for cat, ded in category_deductions.items():
        w = effective_weights.get(cat, 1.0)
        weighted_deductions += ded * w

    final_score = max(0, min(100, round(100 - weighted_deductions)))

    # ━━━ カテゴリ別スコア ━━━
    CATEGORY_LABELS = {
        "core": "🔧 コア品質",
        "template": "📺 テンプレート基準",
        "broadcast": "📡 放送品質",
        "youtube": "▶ YouTube最適化",
        "stability": "🛡️ 安定稼働",
        "accessibility": "♿ アクセシビリティ",
    }

    category_scores = {}
    category_report = []

    for cat in ["stability", "core", "template", "broadcast", "youtube", "accessibility"]:
        max_ded = category_max.get(cat, 0)
        ded = category_deductions.get(cat, 0)

        未計測 = category_skipped.get(cat, 0)
        if max_ded == 0:
            score = None
            # **「実装が無い」と「測れなかった」は別物。** 混ぜると、
            # 検査が全部落ちた回を「まだ作っていないだけ」と読み違える
            status = "❓ 未計測" if 未計測 else "⬜ 未実装"
        else:
            score = max(0, round(100 - (ded / max_ded * 100), 1))
            if score >= 90:
                status = "✅ 優秀"
            elif score >= 70:
                status = "🟢 良好"
            elif score >= 50:
                status = "🟡 要改善"
            else:
                status = "🔴 不合格"

        category_scores[cat] = score
        weight = CATEGORY_WEIGHTS.get(cat, 1.0)
        category_report.append({
            "category": cat,
            "label": CATEGORY_LABELS.get(cat, cat),
            "score": score,
            "status": status,
            "weight": weight,
            "deductions": ded,
            "unchecked": 未計測,
            "plugin_count": sum(1 for p in PLUGIN_REGISTRY if p.category == cat),
        })

    # ━━━ ブロック判定 ━━━
    block_recommended = False
    if block_mode:
        stability_score = category_scores.get("stability")
        core_score = category_scores.get("core")
        if stability_score is not None and stability_score < 50:
            block_recommended = True
        if core_score is not None and core_score < 50:
            block_recommended = True
        if final_score < 60:
            block_recommended = True

    return {
        "total_deductions": round(weighted_deductions),
        "final_score": final_score,
        "feedback": all_feedback,
        "plugin_results": plugin_results,
        "category_scores": category_scores,
        "category_report": category_report,
        "block_recommended": block_recommended,
        # **この点が「全項目を検査した結果」かどうか**（R1.5-C4・19周目）。
        # 落ちたプラグインがあると、その項目は検査されていないのに
        # 減点 0 として点に効いてしまう。値ではなくこの2つで表す。
        "failed_plugins": failed_plugins,
        "all_plugins_ran": not failed_plugins,
        # **点数に関わらず合格させない欠陥**（字幕の欠落など）。名前の一覧
        "blocking": [n for n, r in plugin_results.items()
                     if isinstance(r, dict) and r.get("blocking")],
    }

