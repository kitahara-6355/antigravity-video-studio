"""映像を見る目: 顔と頭の位置・動きを測り、飾りの置き場を自動で決める（AI を呼ばない・0円）。

これまで名前のポップを置くたびに、完成版のコマを1秒ごとに並べて「頭の来る所」を人が測っていた
（指定ファイルの avoid）。ここを機械に置き換える。GPU も課金も要らない。

- 顔の検出は OpenCV の YuNet（`models/face_detection_yunet_2023mar.onnx`・MIT・232KB）。
  CPU で 1コマ 10ms 前後。実写の対談（斜め向きの二人）で使えることを 2026-11-10 に確かめた
- 測った結果は「地図」（JSON）に残す。1コマごとの顔・頭の矩形、動きの大きさ、場面の切れ目、
  色紙や作品が大きく映る区間。座標はどの大きさの動画から測っても 1280x720 に直す
- 地図から、ある時間帯に頭が来る所（avoid）を出し、名前のポップをそこに掛からない所へ置く。
  章の見出し・補足のテロップが頭に掛かる所も一覧にする
- サムネの人物コマの候補（左右）も地図から出す。**選ぶのは人**（候補を並べるまで）
- `scan --expr` で顔ごとに表情も測る（OpenCV Zoo の表情モデル・Apache 2.0・4.8MB・CPU）。
  笑顔の強さ・くっきり・目・顔の下（手で隠れていないか）を地図に残し、サムネの候補は
  「笑顔の山」ごとに選ぶ。表情の無い地図は前の選び方（顔の形だけ）に戻る

使い方（リポジトリ直下で）::

    python -m backend.program_package.vision scan 完成版.mp4 --out map.json
    python -m backend.program_package.vision place SPEC.json --map map.json [--write]
    python -m backend.program_package.vision check SPEC.json --map map.json
    python -m backend.program_package.vision thumbs --map map.json [--video 完成版.mp4 --out DIR]
    python -m backend.program_package.vision sheet 完成版.mp4 --map map.json --at 45 --seconds 8 --out a.jpg

`place` は書き換える中身を出すだけ。`--write` を付けたときだけ指定ファイルを書き換える。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from PIL import Image

W, H = 1280, 720
MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
EXPR_MODEL = Path(__file__).resolve().parent / "models" / "facial_expression_recognition_mobilefacenet_2022july.onnx"
EXPRESSIONS = ("angry", "disgust", "fearful", "happy", "neutral", "sad", "surprised")
HAPPY = EXPRESSIONS.index("happy")
# 顔をそろえる先の 5 点（112x112 の中の両目・鼻・口の両端）。表情モデルの学習時の並び
ALIGN = ((38.2946, 51.6963), (73.5318, 51.5014), (56.0252, 71.7366), (41.5493, 92.3655), (70.7299, 92.2041))
MAP_VERSION = 1
SCAN_WIDTH = 960      # 顔を探すときの横幅。360p の確認用でも顔が 30px 以上になる
MIN_SCORE = 0.6
FLOOR = 560           # 頭の来る所は、頭からこの高さまで（体）を含める。これより下は字幕の所
CUT_MOTION = 0.12     # 動きがこれを超えたら場面の切れ目とみなす
HEAD_PAD = (0.22, 0.42, 0.22, 0.12)  # 顔の矩形から頭（髪）へ広げる割合: 左・上・右・下
CHECK_MARGIN = 0                     # 掛かるかどうかは測った頭そのもので見る（置き場を探すときは 14 の余白）
NEAR_MARGIN = 12                     # 頭までこの距離より近い飾りは「近い」として知らせる
FRONT_TRIM = 0.14                    # 横向きのとき、顔の向いている側を狭める割合
BACK_PAD = 0.35                      # 横向きのとき、後ろ頭の側へさらに広げる割合
PIC_LEVEL = 12        # 列・行の明るさの平均がこれ以下なら黒い縁（0〜255）
PIC_SHARE = 0.98      # 絵のある所は、コマのこの割合で絵がある所（暗転の数コマに引きずられない）


class VisionError(RuntimeError):
    pass


# ---- 動画を読む ----

def probe(video: Path) -> tuple[int, int, float]:
    """(横, 縦, 長さ秒)。スマホの縦の動画（横の絵＋回す印）は、ffmpeg が回した後の縦横で返す。"""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(video)],
        capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    s = j["streams"][0]
    w, h = int(s["width"]), int(s["height"])
    turn = next((float(d["rotation"]) for d in s.get("side_data_list") or [] if "rotation" in d), 0.0)
    if round(turn / 90) % 2:
        w, h = h, w
    return w, h, float(j["format"]["duration"])


def frames(video: Path, fps: float, width: int = SCAN_WIDTH, start: float = 0.0,
           seconds: float | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """(時刻, BGR のコマ) を fps 間隔で順に返す。ffmpeg から生のコマを受け取る。"""
    vw, vh, _ = probe(video)
    height = round(width * vh / vw / 2) * 2
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}"]
    if seconds is not None:
        cmd += ["-t", f"{seconds:.3f}"]
    cmd += ["-i", str(video), "-vf", f"fps={fps},scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    size = width * height * 3
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        i = 0
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield start + i / fps, np.frombuffer(buf, np.uint8).reshape(height, width, 3)
            i += 1


# ---- 黒い縁 ----

def picture_box(bgr: np.ndarray, level: float = PIC_LEVEL) -> list[int] | None:
    """コマの中で絵のある所（黒い縁の内側）[左, 上, 右, 下]。座標は 1280x720。真っ黒なコマは None。

    第2回は引きの画の左右と、寄りの画の上下に黒い縁があり、第1回の枠のままだと章の見出しが縁に掛かった
    （2026-12-16 北原さん「章のタイトルも黒縁にかかっている」）。
    """
    g = bgr.astype(np.float32).mean(axis=2)
    cols = np.where(g.mean(axis=0) > level)[0]
    rows = np.where(g.mean(axis=1) > level)[0]
    if len(cols) == 0 or len(rows) == 0:
        return None
    h, w = g.shape
    return [round(cols[0] * W / w), round(rows[0] * H / h), round((cols[-1] + 1) * W / w), round((rows[-1] + 1) * H / h)]


def frame_of(m: dict, at: float | None = None, seconds: float | None = None,
             share: float = PIC_SHARE) -> list[int] | None:
    """どのコマでも絵がある所（各コマの絵の所の重なり）。at・seconds を渡すとその間だけ。地図が古ければ None。

    暗転や場面の切れ目の数コマに引きずられないよう、辺ごとに share の割合のコマが入る所を取る。
    """
    rows = m["frames"] if at is None else window(m, at, seconds or 0.0)
    boxes = np.array([r["pic"] for r in rows if r.get("pic")], dtype=float)
    if len(boxes) == 0:
        return None
    q = 100 * share
    return [int(np.ceil(np.percentile(boxes[:, 0], q))), int(np.ceil(np.percentile(boxes[:, 1], q))),
            int(np.floor(np.percentile(boxes[:, 2], 100 - q))), int(np.floor(np.percentile(boxes[:, 3], 100 - q)))]


def _alpha_box(alpha: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(alpha)
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None


def off_picture(box: list[int], pic: list[int]) -> bool:
    """飾りの矩形 box が絵のある所 pic からはみ出す（黒い縁に掛かる）か。"""
    return box[0] < pic[0] or box[1] < pic[1] or box[2] > pic[2] or box[3] > pic[3]


# ---- 顔と頭 ----

class Eye:
    """YuNet の顔検出。返す座標は 1280x720。"""

    def __init__(self, min_score: float = MIN_SCORE):
        try:
            import cv2
        except ImportError as e:  # pragma: no cover - 入っていない環境への案内
            raise VisionError("opencv-python-headless が要ります（pip install opencv-python-headless）") from e
        if not MODEL.exists():
            raise VisionError(f"顔検出のモデルがありません: {MODEL}")
        self.cv2 = cv2
        self.min_score = min_score
        self._det = None
        self._size: tuple[int, int] | None = None

    def faces(self, bgr: np.ndarray) -> list[dict]:
        h, w = bgr.shape[:2]
        if self._size != (w, h):
            self._det = self.cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), self.min_score, 0.3, 50)
            self._size = (w, h)
        _, found = self._det.detect(bgr)
        out = []
        for f in (found if found is not None else []):
            x, y, fw, fh = (float(v) for v in f[:4])
            if not (0.03 * h <= fh <= 0.7 * h):  # 小さすぎる・大きすぎるものは顔とみなさない
                continue
            k = W / w
            out.append({
                "box": [round(x * k), round(y * k), round((x + fw) * k), round((y + fh) * k)],
                "score": round(float(f[-1]), 3),
                "marks": [round(float(v) * k) for v in f[4:14]],  # 右目・左目・鼻・口の右・口の左
            })
        return sorted(out, key=lambda d: d["box"][0])


class Expr:
    """顔1つの表情とサムネ向きの手がかりを測る。YuNet の 5 点で顔を 112x112 にそろえてから見る。"""

    def __init__(self):
        import cv2
        if not EXPR_MODEL.exists():
            raise VisionError(f"表情のモデルがありません: {EXPR_MODEL}")
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(EXPR_MODEL))
        self.ref = np.array(ALIGN, np.float32)

    def measure(self, bgr: np.ndarray, face: dict) -> dict | None:
        cv2 = self.cv2
        k = bgr.shape[1] / W
        pts = np.array([v * k for v in face["marks"]], np.float32).reshape(5, 2)
        M, _ = cv2.estimateAffinePartial2D(pts, self.ref, method=cv2.LMEDS)
        if M is None:
            return None
        big = cv2.warpAffine(bgr, M, (112, 224))        # 顔の下（あご〜胸）まで
        rgb = cv2.cvtColor(big[:112], cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        self.net.setInput(((rgb - 0.5) / 0.5).transpose(2, 0, 1)[None])
        logit = self.net.forward()[0]
        g = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
        eyes = [float(g[int(y) - 6:int(y) + 7, int(x) - 10:int(x) + 11].std()) for x, y in ALIGN[:2]]
        low = cv2.resize(g[104:200], (14, 12), interpolation=cv2.INTER_AREA)
        return {"logit": [round(float(x), 3) for x in logit],
                "sharp": round(float(cv2.Laplacian(g[:112], cv2.CV_64F).var()), 1),
                "eyes": [round(x, 2) for x in eyes],
                "low": low.astype(np.uint8).tobytes().hex()}


def head_box(face: list[int], marks: list[int] | None = None) -> list[int]:
    """顔の矩形から、髪まで含めた頭の矩形にする。

    横を向いた顔は、後ろ頭（髪）が顔の矩形の外に大きく出る。鼻の位置で向きを見て、後ろ側を広く取る。
    """
    x0, y0, x1, y1 = face
    w, h = x1 - x0, y1 - y0
    left, top, right, bottom = HEAD_PAD
    if marks:
        turn = (marks[4] - (x0 + x1) / 2) / max(1, w)  # 鼻が右に寄る＝右向き＝後ろ頭は左
        back_left, back_right = min(1.0, max(0.0, turn * 4)), min(1.0, max(0.0, -turn * 4))
        # 後ろ頭の側は広く、顔の向いている側は狭く（顔の矩形が鼻先まで含んでいる）
        left += BACK_PAD * back_left - FRONT_TRIM * back_right
        right += BACK_PAD * back_right - FRONT_TRIM * back_left
    return [max(0, round(x0 - left * w)), max(0, round(y0 - top * h)), min(W, round(x1 + right * w)), min(H, round(y1 + bottom * h))]


def motion_of(prev: np.ndarray | None, cur: np.ndarray) -> float:
    """前のコマとの違いの大きさ（0〜1）。小さく縮めた白黒で比べる。"""
    if prev is None:
        return 0.0
    return round(float(np.abs(cur.astype(np.int16) - prev.astype(np.int16)).mean()) / 255, 4)


def board_box(bgr: np.ndarray) -> list[int] | None:
    """色紙や作品（白い紙に墨）が大きく映っていれば、その矩形（1280x720）。無ければ None。

    白くて四角く、中に墨（暗い所）がある大きな面を探す。墨で欠けた所は面の内側として数える
    （外側の輪郭で見る）。白い上着や明るい机は、四角くないか白さが足りないので外れる。
    """
    import cv2
    h, w = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] > 200) & (hsv[..., 1] < 35)).astype(np.uint8)
    white = cv2.morphologyEx(white, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        area = bw * bh
        fill, hull = cv2.contourArea(c) / area, cv2.contourArea(cv2.convexHull(c)) / area
        large = area >= 0.04 * w * h and bw >= 0.12 * w and bh >= 0.2 * h and fill >= 0.85 and 0.45 <= bw / bh <= 2.2
        # 胸の前に小さく持った色紙。指と墨で輪郭が欠けるので、包む形で四角さを見る（第2回は面積 3.5%・欠け 0.80 で
        # 見落とした）。白い上着は墨が少なく、机の紙は横長なので外れる
        held = area >= 0.025 * w * h and fill >= 0.72 and hull >= 0.88 and 0.7 <= bw / bh <= 1.4
        if not (large or held):
            continue
        gray = cv2.cvtColor(bgr[y:y + bh, x:x + bw], cv2.COLOR_BGR2GRAY)
        ink = float((gray < 90).mean())
        if not ((0.015 if large else 0.09) <= ink <= 0.45):
            continue
        if best is None or area > best[0]:
            k = W / w
            best = (area, [round(x * k), round(y * k), round((x + bw) * k), round((y + bh) * k)])
    return best[1] if best else None


# ---- 地図を作る ----

def small_gray(bgr: np.ndarray) -> np.ndarray:
    """動きを比べる用の 160x90 の白黒。cv2 が無ければ numpy で同じ計算（四角の平均）をする。"""
    try:
        import cv2
    except ImportError:
        from backend.program_package import face_runtime as fr
        return fr.area_resize(fr.gray(bgr), (160, 90))
    return cv2.cvtColor(cv2.resize(bgr, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def scan(video: Path, fps: float = 2.0, start: float = 0.0, seconds: float | None = None,
         progress: bool = False, expr: bool = False, eye=None, ex=None) -> dict:
    """動画を fps 間隔で見て、地図を作る。expr=True なら顔ごとに表情も測る（サムネの候補用）。

    eye・ex を渡せば、その道具で測る（cv2 の無い所では face_runtime の onnxruntime 版）。
    色紙や作品の検出は cv2 があるときだけ。
    """
    try:
        import cv2  # noqa: F401
        has_cv2 = True
    except ImportError:
        has_cv2 = False
    eye = eye or Eye()
    if ex is None and expr:
        ex = Expr()
    vw, vh, dur = probe(video)
    rows = []
    prev = None
    for t, bgr in frames(video, fps, start=start, seconds=seconds):
        small = small_gray(bgr)
        row = {"t": round(t, 3), "faces": eye.faces(bgr), "motion": motion_of(prev, small)}
        if ex is not None:
            for f in row["faces"]:
                e = ex.measure(bgr, f)
                if e:
                    f["expr"] = e
        b = board_box(bgr) if has_cv2 else None
        if b:
            row["board"] = b
        pic = picture_box(bgr)
        if pic:
            row["pic"] = pic
        rows.append(row)
        prev = small
        if progress and len(rows) % 500 == 0:
            print(f"  {t:7.1f} 秒 / {dur:.0f} 秒", file=sys.stderr)
    return {"version": MAP_VERSION, "video": Path(video).name, "source_size": [vw, vh], "size": [W, H],
            "fps": fps, "duration": round(dur, 3), "frames": rows}


def load(path: str | Path) -> dict:
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    if m.get("version") != MAP_VERSION:
        raise VisionError(f"地図の版が違います: {m.get('version')}（作り直してください）")
    return m


def window(m: dict, at: float, seconds: float, pad: float = 0.5) -> list[dict]:
    return [r for r in m["frames"] if at - pad <= r["t"] <= at + seconds + pad]


def cuts(m: dict) -> list[float]:
    """場面の切れ目の時刻。"""
    return [r["t"] for r in m["frames"] if r["motion"] >= CUT_MOTION]


def spans(times: list[float], step: float, gap: float = 2.0, shortest: float = 1.0) -> list[list[float]]:
    """とびとびの時刻を、続いている区間にまとめる。"""
    out: list[list[float]] = []
    for t in times:
        if out and t - out[-1][1] <= gap:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [[a, round(b + step, 3)] for a, b in out if b - a + step >= shortest]


def board_spans(m: dict) -> list[list[float]]:
    """色紙や作品が大きく映っている区間。"""
    return spans([r["t"] for r in m["frames"] if r.get("board")], 1 / m["fps"])


# ---- 頭の来る所 ----

def _iou(a: list[int], b: list[int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def _union(a: list[int], b: list[int]) -> list[int]:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def steady_heads(rows: list[dict], min_score: float = MIN_SCORE) -> list[list[int]]:
    """区間の中の頭の矩形。1コマだけ現れる誤検出（花・小物）は、前後に近い顔が無ければ捨てる。"""
    per = [[head_box(f["box"], f.get("marks")) for f in r["faces"] if f["score"] >= min_score] for r in rows]
    out = []
    for i, heads in enumerate(per):
        near = [h for j in (i - 1, i + 1) if 0 <= j < len(per) for h in per[j]]
        for h in heads:
            if len(per) < 3 or any(_iou(h, o) > 0.2 for o in near):
                out.append(h)
    return out


def head_zones(m: dict, at: float, seconds: float, margin: int = 14, floor: int = FLOOR) -> list[list[int]]:
    """時刻 at から seconds 秒のあいだに頭が来る所（avoid に入れる矩形）。

    近い頭どうしを1つにまとめ（同じ人の小さな動き）、離れた所（身を乗り出した先）は別の矩形にする。
    下端は floor まで伸ばす（頭の下には体があるので、そこにも文字を置かない）。
    """
    zones: list[list[int]] = []
    for h in sorted(steady_heads(window(m, at, seconds)), key=lambda b: (b[0], b[1])):
        for i, z in enumerate(zones):
            if _iou(h, z) > 0.25:
                zones[i] = _union(z, h)
                break
        else:
            zones.append(list(h))
    merged = True
    while merged:  # まとめた結果どうしが重なったら、もう一度まとめる
        merged = False
        for i in range(len(zones)):
            for j in range(i + 1, len(zones)):
                if _iou(zones[i], zones[j]) > 0.25:
                    zones[i] = _union(zones[i], zones.pop(j))
                    merged = True
                    break
            if merged:
                break
    return [[max(0, z[0] - margin), max(0, z[1] - margin), min(W, z[2] + margin), max(min(H, z[3] + margin), floor)]
            for z in sorted(zones)]


def head_mask(m: dict, at: float, seconds: float, margin: int = CHECK_MARGIN) -> np.ndarray:
    """時刻 at から seconds 秒のあいだに頭が通る所（1280x720 の真偽の絵）。

    頭は矩形ではなく丸いので、頭の矩形に内接する楕円で見る。矩形の角に文字の端が
    触れただけのものを「掛かる」と言わないため。
    """
    import cv2
    mask = np.zeros((H, W), np.uint8)
    for x0, y0, x1, y1 in steady_heads(window(m, at, seconds)):
        cv2.ellipse(mask, ((x0 + x1) // 2, (y0 + y1) // 2), ((x1 - x0) // 2 + margin, (y1 - y0) // 2 + margin),
                    0, 0, 360, 255, -1)
    return mask > 0


def covered(alpha: np.ndarray, mask: np.ndarray) -> list[int] | None:
    """飾り（透明度）が頭に掛かる所の矩形。掛からなければ None。"""
    ys, xs = np.where((alpha > 0) & mask)
    if len(xs) < 12:  # 縁取りの数画素は数えない
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def people(m: dict, at: float, seconds: float) -> dict[str, list[int]]:
    """区間にいる人の頭（まとめた矩形）。画面の左半分にいれば left、右半分なら right。"""
    out: dict[str, list[int]] = {}
    for h in steady_heads(window(m, at, seconds)):
        side = "left" if (h[0] + h[2]) / 2 < W / 2 else "right"
        out[side] = _union(out[side], h) if side in out else list(h)
    return out


# ---- 名前のポップを出す秒 ----
# 第1回: 美麗さんは名乗りと同時（0.4 秒）、ゲストは美麗さんの紹介が終わり、二人の画になってから（45.0 秒）。
# 第2回 v1 はゲストを紹介の途中（16.7 秒・名前を呼ぶ前）に出し「紹介文出るの早い」（12-16 北原さん）。
# 1 件目は番組の顔（美麗さん）、2 件目からゲストとして扱う（role で変えられる）。

STOP_LEVELS = ("掛かる", "縁に掛かる", "早い", "分からない")  # 確認用にしない（「近い」は知らせるだけ）
TWO_SHOT_HOLD = 2.0   # 二人の画がこの秒続いたら二人の画とみなす
TWO_SHOT_WITHIN = 15.0
SAME_SHOT = 1.4       # 続くコマで顔の高さがこの倍より変われば、画の切り替わりの途中


def segments_of(spec: dict) -> list[dict]:
    """指定の lock の字幕（本編の秒）。lock が無ければ空。"""
    lock = spec.get("lock")
    if not lock or not Path(lock).exists():
        return []
    return json.loads(Path(lock).read_text(encoding="utf-8")).get("segments") or []


def role_of(spec: dict, i: int) -> str:
    return (spec.get("name_pops") or [])[i].get("role") or ("host" if i == 0 else "guest")


def naming_end(segments: list[dict], name: str) -> float | None:
    """字幕でゲストの名前を呼び終える秒（名前を含む最初の字幕の終わり）。フルネームが無ければ姓＋先生・さん。"""
    flat = [(float(g["start"]), float(g["end"]), str(g["text"]).replace("\n", "").replace("\u3000", ""))
            for g in segments]
    for _, end, text in flat:
        if name in text:
            return end
    family = name[:2]
    for _, end, text in flat:
        if family + "先生" in text or family + "さん" in text:
            return end
    return None


def two_shot_from(m: dict, t0: float, within: float = TWO_SHOT_WITHIN, hold: float = TWO_SHOT_HOLD) -> float | None:
    """t0 から within 秒の中で、左右に一人ずつ顔のある画が hold 秒続き始める秒。

    画がゆっくり切り替わる間は、前の画の大きい顔が残る。顔の大きさが続きのコマとそろうまでは数えない
    （第2回は 1 秒早く、ゲストが薄いうちに名前が出ていた）。"""
    rows = [r for r in m["frames"] if t0 <= r["t"] <= t0 + within + hold]
    need = max(1, round(hold * m["fps"]))
    pairs = []
    for r in rows:
        tall = {"left": [], "right": []}
        for f in r["faces"]:
            if f["score"] >= MIN_SCORE:
                tall["left" if (f["box"][0] + f["box"][2]) / 2 < W / 2 else "right"].append(f["box"][3] - f["box"][1])
        pairs.append((tall["left"][0], tall["right"][0]) if len(tall["left"]) == len(tall["right"]) == 1 else None)
    for k in range(len(rows) - need + 1):
        part = pairs[k:k + need]
        if None in part or any(max(col) > SAME_SHOT * min(col) for col in zip(*part, strict=True)):
            continue
        return rows[k]["t"] if rows[k]["t"] <= t0 + within else None
    return None


def guest_pop_time(segments: list[dict], m: dict | None, name: str) -> dict | None:
    """ゲストの名前のポップを出す秒。名前を呼び終えた後、二人の画になった所（地図が無ければ、次の字幕の頭）。"""
    end = naming_end(segments, name)
    if end is None:
        return None
    if m is not None:
        t = two_shot_from(m, end)
        if t is not None:
            return {"at": round(t, 1), "at_note": f"名前を呼び終えた後（{end:.1f} 秒）、二人の画になった所（自動）"}
    nxt = [float(g["start"]) for g in segments if float(g["start"]) >= end]
    at = nxt[0] if nxt else end
    return {"at": round(at, 1), "at_note": f"名前を呼び終えた後（{end:.1f} 秒）の次の字幕の頭（自動・二人の画は見つからず）"}


def pop_timing(spec: dict, segments: list[dict]) -> list[dict]:
    """ゲストの名前のポップが、名前を呼び終える前に出ていないか。返り値は check と同じ形の一覧。"""
    out = []
    for i, pop in enumerate(spec.get("name_pops", [])):
        if role_of(spec, i) != "guest":
            continue
        end = naming_end(segments, pop["name"])
        if end is None:
            out.append({"kind": "pop", "label": pop["name"], "at": pop.get("at"), "level": "分からない",
                        "hits": [], "why": "字幕に名前が見つからない（ポップを出す秒を確かめられない）"})
        elif pop.get("at") is not None and float(pop["at"]) < end:
            out.append({"kind": "pop", "label": pop["name"], "at": pop["at"], "level": "早い", "hits": [],
                        "why": f"名前を呼び終える {end:.1f} 秒より前に出る"})
    return out


# ---- 名前のポップの大きさ（映っている人に合わせる） ----
# 第2回は第1回と同じ字の大きさ（名前 50・肩書き 24）のまま出し、引きの画で「登場人物と文字の対比が小さすぎる」
# （2026-12-19 北原さん）。名前の字の高さを、その場面の顔の高さに対する比で第1回にそろえる。
# 比（name_per_face）は番組の型（episode_defaults.guest_pop.size_by_face）に書き、第1回の画面で測る。

POP_BASE = {"size": 50, "sub": 24, "pitch": 26}   # 第1回のゲストの形（肩書きと行の間隔は名前に比例させる）
POP_SIZE_MIN, POP_SIZE_MAX = 30, 96


def face_height(m: dict, at: float, seconds: float, side: str | None = None,
                min_score: float = MIN_SCORE) -> float | None:
    """区間の中の顔の高さ（顔の矩形の縦。頭の髪は含めない）の中央値。side（left・right）でその人だけ。"""
    hs = []
    for r in window(m, at, seconds, pad=0.0):
        for f in r["faces"]:
            if f["score"] < min_score:
                continue
            x0, y0, x1, y1 = f["box"]
            if side and (("left" if (x0 + x1) / 2 < W / 2 else "right") != side):
                continue
            hs.append(y1 - y0)
    return float(np.median(hs)) if hs else None


def pop_style(pop: dict, m: dict, side: str | None = None) -> tuple[dict, str] | None:
    """size_by_face の比から、名前のポップの大きさ（size・sub・pitch）を決める。比か顔が無ければ None（元のまま）。"""
    rule = pop.get("size_by_face") or {}
    ratio = rule.get("name_per_face")
    if not ratio or pop.get("at") is None:
        return None
    fh = face_height(m, pop["at"], pop.get("seconds", 7.0), side)
    if not fh:
        return None
    size = int(min(POP_SIZE_MAX, max(POP_SIZE_MIN, round(ratio * fh))))
    k = size / POP_BASE["size"]
    style = {"size": size, "sub": round(POP_BASE["sub"] * k), "pitch": round(POP_BASE["pitch"] * k)}
    return style, f"顔の高さ {fh:.0f} × {ratio:g} → 名前 {size}・肩書き {style['sub']}"


def pop_scale_check(spec: dict, m: dict) -> list[dict]:
    """名前のポップが、映っている人に対して第1回より小さすぎ・大きすぎないか（level「大きさ」。知らせるだけ）。"""
    out = []
    for i, pop in enumerate(spec.get("name_pops", [])):
        ratio = (pop.get("size_by_face") or {}).get("name_per_face")
        if not ratio or pop.get("at") is None:
            continue
        side = pop.get("side") or (("left" if pop["right"] < W / 2 else "right") if pop.get("right") else None)
        fh = face_height(m, pop["at"], pop.get("seconds", 7.0), side)
        if not fh:
            continue
        want = min(POP_SIZE_MAX, max(POP_SIZE_MIN, ratio * fh))
        have = pop.get("size", 56)
        if abs(have - want) / want > 0.15:
            out.append({"kind": "pop", "label": pop["name"], "at": pop["at"], "level": "大きさ", "hits": [],
                        "why": f"名前の字 {have} は、顔の高さ {fh:.0f} に対して第1回の比なら {want:.0f}"})
    return out


def _rows_runs(counts: np.ndarray, at_least: int = 4, gap: int = 3) -> list[list[int]]:
    runs: list[list[int]] = []
    for y in np.where(counts >= at_least)[0]:
        if runs and y - runs[-1][1] <= gap:
            runs[-1][1] = int(y)
        else:
            runs.append([int(y), int(y)])
    return runs


def _name_block(img: Image.Image) -> list[int] | None:
    """画面（1280x720）の中の、ゲストの名前の行（金の字と黒い縁取り）の矩形 [左, 上, 右, 下]。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    gold = (r > 150) & (g > 100) & (b < 120) & (r - b > 60)
    gold[H * 2 // 3:] = False
    ys, xs = np.where(gold)
    if len(xs) < 30:
        return None
    x0, x1 = int(np.percentile(xs, 2)) - 12, int(np.percentile(xs, 98)) + 12
    dark = a[:, max(0, x0):x1].max(axis=2) < 70
    gy = int(np.median(ys))
    for top, bottom in _rows_runs(dark.sum(axis=1)):
        if top <= gy <= bottom:
            return [max(0, x0), top, x1, bottom + 1]
    return None


def picture_of_still(img: Image.Image) -> Image.Image:
    """スマホやパソコンのスクショから、動画の絵の所（16:9）を切り出して 1280x720 にする。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    rows = np.where(a.mean(axis=(1, 2)) > 40)[0]
    if len(rows):
        img = img.crop((0, int(rows.min()), img.size[0], int(rows.max()) + 1))
    w, h = img.size
    if abs(w / h - 16 / 9) > 0.02:   # 上下の余りを、真ん中を残して 16:9 に切る
        nh = round(w * 9 / 16)
        if nh < h:
            img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    return img.convert("RGB").resize((W, H))


def measure_pop_still(img: Image.Image, name: str, lines: list[str] | None = None) -> dict:
    """スクショ1枚から、名前の字の大きさと、名前に近い人の顔の高さ、その比（name_per_face）を測る。

    名前の行の高さ（縁取りまで）を、同じ名前を name_card で描いた時の高さと比べて字の大きさに直す。
    第1回の画面で測った比を番組の型（guest_pop.size_by_face）に書く（2026-12-19）。"""
    from PIL import Image

    from backend.program_package import episode as ep
    from backend.program_package import face_runtime as fr
    pic = picture_of_still(img)
    block = _name_block(pic)
    if not block:
        raise VisionError("名前の金の字が見つからない（名前の出ている画面のスクショか確かめてください）")
    def drawn(size: int) -> int:   # 同じ名前を size で描いた時の、名前の行の高さ（縁取りの太さは字の大きさで変わらない）
        bg = Image.new("RGB", (W, H), (200, 160, 180))
        ref = ep.name_card([], name, 200, 1100, 26, size, 24)
        bg.paste(ref, (0, 0), ref)
        rb = _name_block(bg)
        if not rb:
            raise VisionError("見本の名前を測れない（フォント）")
        return rb[3] - rb[1]
    want = block[3] - block[1]
    lo, hi = 20, 160
    while hi - lo > 1:               # 高さは大きさとともに増えるので、二分で探す
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if drawn(mid) <= want else (lo, mid)
    h_lo, h_hi = drawn(lo), drawn(hi)
    size = lo + (want - h_lo) / (h_hi - h_lo) if h_hi != h_lo else float(lo)
    eye, _, _ = fr.tools(expr=False)
    faces = [f for f in eye.faces(np.asarray(pic)[:, :, ::-1].copy()) if f["score"] >= MIN_SCORE]
    if not faces:
        raise VisionError("顔が見つからない")
    cx = (block[0] + block[2]) / 2
    near = min(faces, key=lambda f: abs((f["box"][0] + f["box"][2]) / 2 - cx))
    fh = near["box"][3] - near["box"][1]
    return {"name_size": round(size, 1), "face_height": fh, "name_per_face": round(size / fh, 3),
            "name_box": block, "face_box": [int(v) for v in near["box"]], "faces": len(faces)}


# ---- 飾りの置き場 ----

def _hit(alpha: np.ndarray, zones: list[list[int]]) -> bool:
    return any(alpha[z[1]:z[3], z[0]:z[2]].any() for z in zones)


def place_pop(pop: dict, zones: list[list[int]], target: list[int] | None = None,
              busy: list[list[int]] | None = None, step: int = 12, gap: int = 8) -> dict | None:
    """名前のポップを、頭の来る所（zones）にも他の飾り（busy）にも掛からない所へ置く。

    いちばん大きい文字のまま置ける所を先に探し、無ければ行の間隔と名前を少し詰める。
    target（その人の頭）に近い所を選ぶ。置ける所が無ければ None。
    """
    from backend.program_package import episode as ep
    fx0, fy0, fx1, _ = ep.th.FRAME
    blocked = zones + (busy or [])
    # 探すときは gap だけ広げた矩形で見る（ぎりぎりに置かない）
    wide = [[z[0] - gap, z[1] - gap, z[2] + gap, z[3] + gap] for z in blocked]
    p0, s0, u0 = pop.get("pitch", 30), pop.get("size", 56), pop.get("sub", 24)
    if pop.get("size_by_face"):  # 人に合わせた大きさ: 少しずつ（9 割・8 割）詰める
        styles = [(round(p0 * k), round(s0 * k), round(u0 * k)) for k in (1.0, 0.9, 0.8)]
    else:
        styles = [(p0, s0, u0), (26, 50, 24), (24, 44, 24)]
    for pitch, size, sub in dict.fromkeys(styles):
        base = {**pop, "pitch": pitch, "size": size, "sub": sub, "y": 200, "right": 1000}  # 端で切れない所で形を測る
        a = np.asarray(ep.pop_card(base))[..., 3]
        ys, xs = np.where(a)
        if not len(xs):
            return None
        cw, chh = int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1
        top0, left0 = int(ys.min()), int(xs.min())
        card = a[top0:top0 + chh, left0:left0 + cw]
        best = None
        for y in range(fy0 + 4, FLOOR - chh, step):
            for x in range(fx0 + 8, fx1 - 8 - cw, step):
                if any(not (x + cw <= z[0] or z[2] <= x or y + chh <= z[1] or z[3] <= y)
                       and card[max(0, z[1] - y):z[3] - y, max(0, z[0] - x):z[2] - x].any() for z in wide):
                    continue
                if target:
                    tx, ty = (target[0] + target[2]) / 2, target[1]
                    # 頭の真上か、横の壁。離れるほど悪い。高さのずれは横より重く見る
                    cost = abs(x + cw / 2 - tx) + 1.5 * abs(y + chh / 2 - max(fy0 + chh / 2, ty - chh / 2))
                else:
                    cost = y + abs(x + cw / 2 - (fx0 + fx1) / 2) * 0.2
                if best is None or cost < best[0]:
                    best = (cost, x, y)
        if best:
            _, x, y = best
            placed = {**pop, "pitch": pitch, "size": size, "sub": sub, "y": y - (top0 - 200),
                      "right": x + cw + (1000 - left0 - cw)}
            if not _hit(np.asarray(ep.pop_card(placed))[..., 3], blocked):
                return placed
    return None


def overlay_times(spec: dict, body: list[tuple[float, str]]) -> list[dict]:
    """本編に出す飾り（章の見出し・テロップ・名前のポップ）の一覧。時刻は完成版の時刻。"""
    from backend.program_package import episode as ep
    out = []
    for n, (t, title) in enumerate(body, start=1):
        if title not in spec.get("chapters_skip", []):
            out.append({"kind": "chapter", "n": n, "label": f"第{n}章 {title}", "at": t + (0.5 if n == 1 else 1.0),
                        "seconds": spec.get("chapter_seconds", 4.0),
                        "card": lambda n=n, title=title, right=None: ep.chapter_card(
                            n, title, (n in spec.get("chapters_right", [])) if right is None else right)})
    for tp in spec.get("telops", []):
        out.append({"kind": "telop", "label": tp["head"], "at": tp["at"], "seconds": tp.get("seconds", 5.0),
                    "card": lambda tp=tp: ep.telop_card(tp["head"], tp["body"])})
    for i, pop in enumerate(spec.get("name_pops", [])):
        if pop.get("at") is None:
            continue  # 出す秒がまだ決まっていない（place が決める）
        out.append({"kind": "pop", "i": i, "label": pop["name"], "at": pop["at"], "seconds": pop.get("seconds", 7.0),
                    "card": lambda pop=pop: ep.pop_card(pop)})
    return out


def _bbox(im) -> list[int] | None:
    b = im.getbbox()
    return list(b) if b else None


def check(spec: dict, m: dict, body: list[tuple[float, str]], segments: list[dict] | None = None) -> list[dict]:
    """飾りが頭に掛かる所（level「掛かる」）、掛からないが頭のすぐそばの所（「近い」）、
    章の見出しやテロップが黒い縁に掛かる所（「縁に掛かる」・地図に絵の所があるとき）の一覧。"""
    from backend.program_package import episode as ep
    ep.use_frame(spec)
    out = []
    for o in overlay_times(spec, body):
        alpha = np.asarray(o["card"]())[..., 3]
        pic = frame_of(m, o["at"], o["seconds"])
        box = _alpha_box(alpha) if pic else None
        if box and o["kind"] != "pop" and off_picture(box, pic):
            out.append({"kind": o["kind"], "label": o["label"], "at": o["at"], "level": "縁に掛かる",
                        "hits": [box], "picture": pic})
        for level, margin in (("掛かる", CHECK_MARGIN), ("近い", NEAR_MARGIN)):
            hit = covered(alpha, head_mask(m, o["at"], o["seconds"], margin))
            if hit:
                out.append({"kind": o["kind"], "label": o["label"], "at": o["at"], "level": level, "hits": [hit]})
                break
    out += pop_scale_check(spec, m)
    segs = segments_of(spec) if segments is None else segments
    if segs:
        out += pop_timing(spec, segs)
    return out


def place(spec: dict, m: dict, body: list[tuple[float, str]], segments: list[dict] | None = None) -> dict:
    """指定ファイルの飾りを、地図に合わせて置き直した案を返す。

    - 名前のポップ: avoid を測った値に入れ替え、掛かるなら置き直す
    - 章の見出し: 左上で頭に掛かるなら右上へ（chapters_right）
    変えた所は changes に残す。置けなかったものは unplaced に残す（人が見て決める）。
    """
    from backend.program_package import episode as ep
    new = json.loads(json.dumps(spec))
    changes, unplaced = [], []
    # 絵のある所: 指定が無ければ映像から測る（第1回は手で測った値・第2回は測らずに第1回の値のままだった）
    if not new.get("frame"):
        f = frame_of(m)
        if f and list(f) != list(ep.DEFAULT_FRAME):
            new["frame"] = f
            new["frame_note"] = f"黒い縁の内側。映像から自動で測った（vision・{m['video']}）"
            changes.append(f"絵のある所（黒い縁の内側）を測った値に: {f}")
    ep.use_frame(new)
    # ゲストの名前のポップを出す秒: 指定が無い（at が空）か at_auto なら、字幕と地図から決める
    segs = segments_of(new) if segments is None else segments
    for i, pop in enumerate(new.get("name_pops", [])):
        if role_of(new, i) == "guest" and (pop.get("at") is None or pop.get("at_auto")):
            t = guest_pop_time(segs, m, pop["name"]) if segs else None
            if t:
                pop.update(t)
                changes.append(f"{pop['name']}: 名前のポップを {t['at']} 秒に（{t['at_note']}）")
            else:
                unplaced.append(f"{pop['name']}: 字幕に名前が見つからず、出す秒を決められない")
    overlays = overlay_times(new, body)
    # 章の見出し
    right = set(new.get("chapters_right", []))
    for o in [o for o in overlays if o["kind"] == "chapter"]:
        heads = head_mask(m, o["at"], o["seconds"])
        free = {r: covered(np.asarray(o["card"](right=r))[..., 3], heads) is None for r in (False, True)}
        want = (o["n"] in right)
        if not free[want] and free[not want]:
            (right.add if not want else right.discard)(o["n"])
            changes.append(f"{o['label']}: 見出しを{'右上' if not want else '左上'}へ")
        elif not free[want]:
            unplaced.append(f"{o['label']}: 左上も右上も頭に掛かる")
    if right or "chapters_right" in new:
        new["chapters_right"] = sorted(right)
    # 名前のポップ
    overlays = overlay_times(new, body)
    for i, pop in enumerate(new.get("name_pops", [])):
        if pop.get("at") is None:
            continue
        at, sec = pop["at"], pop.get("seconds", 7.0)
        zones = head_zones(m, at, sec)
        if not zones:
            unplaced.append(f"{pop['name']}: この時間帯に顔が見つからない（置き場は元のまま）")
            continue
        who = people(m, at, sec)
        side = pop.get("side") or (next(iter(who)) if len(who) == 1 else None)
        if side is None and pop.get("right"):
            side = "left" if pop["right"] < W / 2 else "right"
        busy = [b for o in overlays if o["kind"] != "pop" and o["at"] < at + sec and at < o["at"] + o["seconds"]
                for b in [_bbox(o["card"]())] if b]
        scaled = pop_style(pop, m, side)
        if scaled and any(pop.get(k) != v for k, v in scaled[0].items()):
            pop = {**pop, **scaled[0], "size_note": scaled[1]}
            new["name_pops"][i] = pop
            changes.append(f"{pop['name']}: 名前のポップの大きさを人に合わせた（{scaled[1]}）")
        measured = {**pop, "avoid": zones,
                    "avoid_note": f"この{sec:g}秒に頭が来る所。映像から自動で測った（vision・{m['video']}）"}
        from backend.program_package import episode as ep
        if not _hit(np.asarray(ep.pop_card(measured))[..., 3], zones + busy):
            new["name_pops"][i] = measured
            if measured.get("avoid") != pop.get("avoid"):
                changes.append(f"{pop['name']}: avoid を測った値に（置き場はそのまま）")
            continue
        if pop.get("avoid") and not _hit(np.asarray(ep.pop_card(pop))[..., 3], busy) and \
                covered(np.asarray(ep.pop_card(pop))[..., 3], head_mask(m, at, sec)) is None:
            continue  # 余白は狭いが、測った頭そのものには掛からない。人が決めた置き場を動かさない
        placed = place_pop(measured, zones, who.get(side) if side else None, busy)
        if placed:
            new["name_pops"][i] = placed
            changes.append(f"{pop['name']}: 頭に掛かるので置き直し（y={placed['y']}・right={placed['right']}・"
                           f"名前の大きさ {placed['size']}）")
        else:
            new["name_pops"][i] = measured
            unplaced.append(f"{pop['name']}: 掛からない置き場が見つからない")
    return {"spec": new, "changes": changes, "unplaced": unplaced}


# ---- サムネの人物コマの候補 ----

def face_quality(f: dict) -> float:
    """顔1つの「サムネ向き」の点。大きく・はっきり検出され・こちらを向き・口が開いている（笑顔）ほど高い。"""
    _, y0, _, y1 = f["box"]
    mk = f["marks"]
    eye = max(1.0, abs(mk[2] - mk[0]))
    mid = (mk[0] + mk[2]) / 2
    front = max(0.0, 1 - abs(mk[4] - mid) / eye)          # 鼻が両目の真ん中に近いほど正面
    smile = min(1.5, abs(mk[8] - mk[6]) / eye)            # 口の幅 ÷ 目の間隔
    size = min(1.0, (y1 - y0) / 140)
    return round(f["score"] * (0.35 + 0.65 * front) * (0.5 + 0.5 * size) * (0.6 + 0.4 * smile), 4)


def thumb_candidates(m: dict, side: str, n: int = 12, apart: float | None = None,
                     weights: dict | None = None) -> list[dict]:
    """左（left）か右（right）の人の、サムネ向きのコマの候補。

    地図に表情があれば笑顔の山ごとに選ぶ（smile_candidates）。無ければ顔の形だけで選び、
    時刻が apart 秒（既定 20）より近いものは1つにする。
    """
    if any("expr" in f for r in m["frames"] for f in r["faces"]):
        return smile_candidates(m, side, n=n, apart=3.0 if apart is None else apart, weights=weights)
    apart = 20.0 if apart is None else apart
    found = []
    rows = m["frames"]
    for i, r in enumerate(rows):
        if r.get("board") or r["motion"] >= CUT_MOTION:
            continue
        still = 1 - min(1.0, max(r["motion"], rows[i + 1]["motion"] if i + 1 < len(rows) else 0) / 0.03)
        for f in r["faces"]:
            cx = (f["box"][0] + f["box"][2]) / 2
            if (cx < W / 2) == (side == "left"):
                found.append({"t": r["t"], "score": round(face_quality(f) * (0.7 + 0.3 * still), 4), "box": f["box"]})
    picked: list[dict] = []
    for c in sorted(found, key=lambda c: -c["score"]):
        if all(abs(c["t"] - p["t"]) >= apart for p in picked):
            picked.append(c)
            if len(picked) == n:
                break
    return picked


SMILE_FLOOR = 5.0     # 笑顔の差（happy − ほかの最大）がこれ未満は笑顔とみなさない
SMILE_TOP = 0.90      # その人の中で上位 1 割の笑顔だけを見る
HILL_GAP = 1.0        # 笑顔のコマがこれより離れたら別の山
PER_HILL = 2          # 1つの山から出すのは2コマまで（似たコマばかりにしない）
PER_MINUTE = 3        # 1分から出すのは3コマまで
BOTH_NEAR = 2.0       # 相手もこの秒数以内に笑っていれば「二人とも笑顔」
# 点の重み（2026-11-15 設計の初期値）。美麗さんの二択（thumb_pick）で学んだ重みがあれば、人ごとに置き換わる
SMILE_WEIGHTS = {"smile": 0.55, "sharp": 0.2, "eyes": 0.15, "both": 0.1, "mouth": 0.0}


def _rank(a: np.ndarray) -> np.ndarray:
    """その人の中での順位（0〜1）。人や収録で明るさ・大きさが違っても比べられる。"""
    return np.argsort(np.argsort(a)) / max(1, len(a))


def _smile_table(m: dict, side: str) -> dict | None:
    """片側の人の、表情を測った顔の一覧（コマごとに一番大きい顔）。"""
    rows = []
    for r in m["frames"]:
        mine = [f for f in r["faces"] if "expr" in f and ((f["box"][0] + f["box"][2]) / 2 < W / 2) == (side == "left")]
        if mine:
            f = max(mine, key=lambda f: f["box"][3] - f["box"][1])
            rows.append((r, f))
    if not rows:
        return None
    lg = np.array([f["expr"]["logit"] for _, f in rows], float)
    margin = lg[:, HAPPY] - np.delete(lg, HAPPY, 1).max(1)
    mouth = np.array([abs(f["marks"][8] - f["marks"][6]) / max(1, abs(f["marks"][2] - f["marks"][0])) for _, f in rows])
    low = np.array([np.frombuffer(bytes.fromhex(f["expr"]["low"]), np.uint8) for _, f in rows], float)
    occ = np.abs(low - np.median(low, 0)).mean(1)       # 顔の下がいつもと違う＝手や物で隠れている
    return {"t": np.array([r["t"] for r, _ in rows]), "rows": rows, "margin": margin, "pm": _rank(margin),
            "mouth": _rank(mouth), "occ": _rank(occ),
            "sharp": _rank(np.array([f["expr"]["sharp"] for _, f in rows])),
            "eyes": _rank(np.array([min(f["expr"]["eyes"]) for _, f in rows])),
            "thr": max(SMILE_FLOOR, float(np.quantile(margin, SMILE_TOP))), "margins": margin}


def smile_candidates(m: dict, side: str, n: int = 12, apart: float = 3.0, top: float = SMILE_TOP,
                     weights: dict | None = None) -> list[dict]:
    """笑顔の山ごとに選ぶサムネの候補（2026-11-15 設計・久木田回で上位12に正解6中5）。

    1. その人の中で上位1割かつ差 5 以上の笑顔だけを残す。手で隠れた・口が閉じすぎ・ぼけ・目つぶりは落とす
    2. 場面の切れ目と色紙の映るコマは落とす
    3. 1秒以内に続く笑顔を1つの山にし、山ごとに2コマ・3秒以上離して・1分に3コマまで
    4. 点は 笑顔 0.55・くっきり 0.2・目 0.15・二人とも笑顔 0.1
    """
    p = _smile_table(m, side)
    if p is None:
        return []
    o = _smile_table(m, "right" if side == "left" else "left")
    other = o["t"][o["margin"] >= o["thr"]] if o is not None else np.array([])
    if top != SMILE_TOP:
        p["thr"] = max(SMILE_FLOOR, float(np.quantile(p["margins"], top)))
    wt = {**SMILE_WEIGHTS, **(weights or {})}
    ok = ((p["margin"] >= p["thr"]) & (p["occ"] < 0.97) & (p["mouth"] > 0.10)
          & (p["sharp"] > 0.2) & (p["eyes"] > 0.1))
    for i, (r, _) in enumerate(p["rows"]):
        if r.get("board") or r["motion"] >= CUT_MOTION:
            ok[i] = False
    hills: list[list[int]] = []
    for i in np.where(ok)[0]:
        if hills and p["t"][i] - p["t"][hills[-1][-1]] <= HILL_GAP:
            hills[-1].append(int(i))
        else:
            hills.append([int(i)])
    found = []
    for h, idx in enumerate(hills):
        both = any(np.any(np.abs(other - p["t"][i]) <= BOTH_NEAR) for i in idx)
        for i in idx:
            feat = {"smile": float(p["pm"][i]), "sharp": float(p["sharp"][i]), "eyes": float(p["eyes"][i]),
                    "both": 1.0 if both else 0.0, "mouth": float(p["mouth"][i])}
            q = sum(wt[k] * feat[k] for k in wt if k in feat)
            found.append({"t": float(p["t"][i]), "score": round(float(q), 4), "box": p["rows"][i][1]["box"],
                          "hill": h, "both": both, "smile": round(float(p["margin"][i]), 2),
                          "feat": {k: round(v, 3) for k, v in feat.items()}})
    picked: list[dict] = []
    hill_n: dict[int, int] = {}
    minute_n: dict[int, int] = {}
    for c in sorted(found, key=lambda c: (-c["score"], c["t"])):
        mi = int(c["t"] // 60)
        if (hill_n.get(c["hill"], 0) >= PER_HILL or minute_n.get(mi, 0) >= PER_MINUTE
                or any(abs(c["t"] - x["t"]) < apart for x in picked)):
            continue
        picked.append(c)
        hill_n[c["hill"]] = hill_n.get(c["hill"], 0) + 1
        minute_n[mi] = minute_n.get(mi, 0) + 1
        if len(picked) == n:
            break
    return picked


SMILE_WEAK = 0.0      # 笑顔の強さ（いちばん強いほかの表情との差）がこれ以下なら「弱い」。第2回の公開用は 5.7 と 6.0


def thumb_faces(path: str | Path, eye=None, ex=None) -> list[str]:
    """できたサムネの2人の表情。笑顔がほかの表情に負けている人を知らせる（真顔を選ぶこともあるので止めない）。"""
    import cv2
    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return ["サムネの絵を読めない"]
    img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
    faces = sorted((eye or Eye()).faces(img), key=lambda f: f["box"][1] - f["box"][3])[:2]
    if len(faces) < 2:
        return [f"サムネに見つかった顔が {len(faces)} 人（隠れている・小さい・横を向きすぎ）"]
    ex, out = ex or Expr(), []
    for f in sorted(faces, key=lambda f: f["box"][0]):
        logit = np.array((ex.measure(img, f) or {"logit": [0.0] * len(EXPRESSIONS)})["logit"])
        if logit[HAPPY] - np.delete(logit, HAPPY).max() <= SMILE_WEAK:
            out.append(f"サムネの{'左' if (f['box'][0] + f['box'][2]) / 2 < W / 2 else '右'}の人の笑顔が弱い（別の候補もある）")
    return out


def pairs(left: list[dict], right: list[dict], near: float = BOTH_NEAR) -> list[tuple[dict, dict]]:
    """左右の候補のうち、時刻が近い（二人とも笑っている）組。点の高い順。"""
    out = [(a, b) for a in left for b in right if abs(a["t"] - b["t"]) <= near]
    return sorted(out, key=lambda ab: -(ab[0]["score"] + ab[1]["score"]))


def trim(m: dict, start: float = 0.0, end: float | None = None) -> dict:
    """地図を本編の区間だけにする（OP・ED の飾りの画面を候補に入れないため）。"""
    return dict(m, frames=[r for r in m["frames"] if r["t"] >= start and (end is None or r["t"] < end)])


def board_candidates(m: dict, n: int = 6) -> list[dict]:
    """色紙や作品が映る区間ごとに、一番止まっていて大きく映るコマを1つ（サムネの作品の候補）。"""
    out = []
    for a, b in board_spans(m):
        rows = [r for r in m["frames"] if a <= r["t"] < b and r.get("board")]
        if not rows:
            continue
        def area(r):
            x0, y0, x1, y1 = r["board"]
            return (x1 - x0) * (y1 - y0)
        best = max(rows, key=lambda r: (area(r) * (1 - min(1.0, r["motion"] / 0.03)), -r["t"]))
        out.append({"t": best["t"], "box": best["board"], "seconds": round(b - a, 2)})
    return sorted(out, key=lambda c: -c["seconds"])[:n]


SHIKISHI_INSET = 0.04  # 色紙の切り出しは紙の内側へこの割合だけ詰める（金縁や背景を入れない）


def shikishi_pick(m: dict, reveal_at: float | None, source_size: tuple[int, int],
                  inset: float = SHIKISHI_INSET) -> dict | None:
    """書いた色紙を見せた後の、一番止まって大きく映るコマと、その紙の切り出し（source の画素）。

    第2回 v1 は色紙の場所を絵を見ずに決め（12-17 の下書き）、サムネと ED の色紙がずれた（12-16 北原さん
    「字の額縁ズレて変じゃない？」）。地図の色紙の検出（board）から決める。reveal_at（揮毫の門の「書きました」の秒）
    があれば、その後の区間を選ぶ。返り値は {at, crop, note}。見つからなければ None（人が決める）。
    """
    cands = board_candidates(m, n=50)
    if reveal_at is not None:
        after = [c for c in cands if c["t"] >= reveal_at - 1.0]
        cands = sorted(after, key=lambda c: c["t"]) or cands
    if not cands:
        return None
    c = cands[0]
    x0, y0, x1, y1 = c["box"]
    dx, dy = (x1 - x0) * inset, (y1 - y0) * inset
    k = source_size[0] / W
    crop = [round((x0 + dx) * k), round((y0 + dy) * k), round((x1 - dx) * k), round((y1 - dy) * k)]
    return {"at": c["t"], "crop": crop,
            "note": f"地図の色紙の検出から自動（{c['t']:.1f} 秒・映る区間 {c['seconds']} 秒）"}


# 色紙の端の門: 切り出しの端に紙の外（背景・金縁・紙の縁の線）や指が入っていないか。
# 第2回 v1 は切り出しが紙からずれ、OP の最後と ED の色紙の端に背景が帯で残った（12-16 北原さん「額縁ズレ」）。
EDGE_BAND = 0.08    # 端から見る幅（紙の短い辺に対する割合）
EDGE_OFF = 40       # 紙の色からこれだけ離れた画素を「紙でない」とする（0〜255）
EDGE_LINE = 0.7     # 1 本の行（列）のうちこの割合が紙でなければ、まっすぐな線（紙の外か縁）
FINGER_SHARE = 0.03  # 端の帯のうち肌の色がこの割合を超えたら指が入っている
TRIM_MAX = 0.12     # 線を避けて内へ詰めるのは辺の長さのこの割合まで
SIDE_NAMES = {"top": "上", "bottom": "下", "left": "左", "right": "右"}


def _paper(a: np.ndarray) -> np.ndarray:
    """紙の色: 内側（端の帯を除く）の画素の中央値。墨は少ないので紙の色になる。"""
    h, w = a.shape[:2]
    d = max(2, round(min(h, w) * EDGE_BAND))
    inner = a[d:h - d, d:w - d].reshape(-1, 3)
    return np.median(inner if len(inner) else a.reshape(-1, 3), axis=0)


def _side_lines(off: np.ndarray, side: str, d: int) -> list[int]:
    """端の帯の中で、紙でない画素が EDGE_LINE 以上並ぶ行（列）の、端からの距離。"""
    if side == "top":
        share = off[:d].mean(axis=1)
    elif side == "bottom":
        share = off[::-1][:d].mean(axis=1)
    elif side == "left":
        share = off[:, :d].mean(axis=0)
    else:
        share = off[:, ::-1][:, :d].mean(axis=0)
    return [i for i, v in enumerate(share) if v >= EDGE_LINE]


def _skin(a: np.ndarray) -> np.ndarray:
    r, g, b = (a[..., i].astype(float) for i in range(3))
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cr = 0.5 * r - 0.4187 * g - 0.0813 * b + 128
    cb = -0.1687 * r - 0.3313 * g + 0.5 * b + 128
    return (y > 60) & (cr > 138) & (cr < 175) & (cb > 85) & (cb < 128) & (r > g) & (g > b)


def shikishi_edges(img) -> dict:
    """切り出した色紙の絵（PIL か RGB の配列）の四つの端を見る。

    返り値: {"problems": [文], "lines": {辺: 端から線までの画素}, "fingers": [辺]}。problems が空なら合格。
    線は行（列）の大半が紙の色でないまっすぐな並び（背景の帯・金縁・紙の縁）。墨の線は一部だけなので数えない。
    """
    a = np.asarray(img.convert("RGB") if hasattr(img, "convert") else img)[..., :3]
    h, w = a.shape[:2]
    d = max(2, round(min(h, w) * EDGE_BAND))
    paper = _paper(a)
    off = np.abs(a.astype(float) - paper).max(axis=2) > EDGE_OFF
    skin = _skin(a) & off
    lines, fingers, problems = {}, [], []
    for side in ("top", "bottom", "left", "right"):
        got = _side_lines(off, side, d)
        if got:
            lines[side] = max(got) + 1
            problems.append(f"{SIDE_NAMES[side]}の端に紙の外か縁の線（端から {lines[side]} 画素）")
        band = {"top": skin[:d], "bottom": skin[h - d:], "left": skin[:, :d], "right": skin[:, w - d:]}[side]
        if band.mean() > FINGER_SHARE:
            fingers.append(side)
            problems.append(f"{SIDE_NAMES[side]}の端に指（肌の色）が入っている")
    return {"problems": problems, "lines": lines, "fingers": fingers}


def shikishi_trim(img, crop: list[int]) -> list[int] | None:
    """端の線を避けて切り出しを内へ詰めた crop（元の画素）。詰めても直らない・詰めすぎになるなら None。

    img は crop で切り出した絵。指は詰めても消えるとは限らないので、ここでは直さない（人が別のコマを選ぶ）。
    """
    e = shikishi_edges(img)
    if e["fingers"]:
        return None
    if not e["lines"]:
        return list(crop)
    x0, y0, x1, y1 = crop
    w, h = img.size if hasattr(img, "size") else (img.shape[1], img.shape[0])
    sx, sy = (x1 - x0) / w, (y1 - y0) / h
    cut = {k: v + 2 for k, v in e["lines"].items()}
    if any(cut.get(k, 0) > TRIM_MAX * (w if k in ("left", "right") else h) for k in cut):
        return None
    out = [round(x0 + cut.get("left", 0) * sx), round(y0 + cut.get("top", 0) * sy),
           round(x1 - cut.get("right", 0) * sx), round(y1 - cut.get("bottom", 0) * sy)]
    sub = (img if hasattr(img, "crop") else None)
    if sub is not None:
        lx, ty = cut.get("left", 0), cut.get("top", 0)
        again = shikishi_edges(sub.crop((lx, ty, w - cut.get("right", 0), h - cut.get("bottom", 0))))
        if again["problems"]:
            return None
    return out


BOARD_PAD = 0.12      # 掃除した色紙の、字の周りに残す紙（thumbnail.shikishi が下端 10% を消しても字に掛からない）
BOARD_COVERED = 0.1   # 指などで隠れた所がこの割合を超えたら、字が欠けている見込みなので使わない


def board_clean(img, box: list[int]) -> np.ndarray | None:
    """傾きを直し、持っている指と紙の縁を紙の色で埋めた色紙（RGB）。隠れた所が大きいか、紙が見つからなければ None。

    img は収録のコマ、box は色紙のおおよその四角。第2回は、両手で持った色紙の字が端まであり、切り出しを詰めると
    字が切れ、詰めないと指が残るので、指の場所を手で書いていた（2026-12-23）。墨は塗りつぶさない。"""
    import cv2
    rgb = np.asarray(img.convert("RGB") if hasattr(img, "convert") else img)[..., :3]
    x0, y0, x1, y1 = box
    p = round(0.08 * max(x1 - x0, y1 - y0))
    ox, oy = max(0, x0 - p), max(0, y0 - p)
    near = rgb[oy:y1 + p, ox:x1 + p]
    hsv = cv2.cvtColor(near, cv2.COLOR_RGB2HSV)
    white = cv2.morphologyEx(((hsv[..., 2] > 190) & (hsv[..., 1] < 40)).astype(np.uint8), cv2.MORPH_OPEN,
                             np.ones((3, 3), np.uint8))
    n, label, stats, _ = cv2.connectedComponentsWithStats(white)
    if n < 2:
        return None
    paper_part = label == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    (cx, cy), (w, h), tilt = cv2.minAreaRect(cv2.findNonZero(paper_part.astype(np.uint8)))
    if tilt > 45:
        tilt, w, h = tilt - 90, h, w
    if min(w, h) < 40:
        return None
    turn = cv2.getRotationMatrix2D((cx, cy), tilt, 1)
    w, h = round(w * 0.98), round(h * 0.98)
    turn[:, 2] += (w / 2 - cx, h / 2 - cy)
    a = cv2.warpAffine(near, turn, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    off = np.abs(a.astype(float) - _paper(a)).max(axis=2) > EDGE_OFF / 2
    ink = (a.max(axis=2) < 115) & (a.max(axis=2).astype(int) - a.min(axis=2) < 35)
    odd = off & ~ink
    skin = _skin(a) & odd
    n, label, _, _ = cv2.connectedComponentsWithStats(
        cv2.morphologyEx(odd.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)), connectivity=4)
    yy, xx = np.mgrid[:h, :w]
    depth = np.minimum.reduce([yy, xx, h - 1 - yy, w - 1 - xx])
    cover = np.zeros((h, w), bool)
    for k in range(1, n):  # 端につながった、指か、紙の縁の細い線
        part = label == k
        if depth[part].min() < 2 and (skin[part].mean() > 0.3 or depth[part].max() <= 5):
            cover |= part
    if cover.mean() > BOARD_COVERED:
        return None
    grow = np.ones((5, 5), np.uint8)
    cover = cv2.dilate(cover.astype(np.uint8), grow).astype(bool) & ~ink
    keep = cv2.dilate(((off & ~cover) | ink).astype(np.uint8), grow).astype(bool) & ~cover   # 墨と、かすれと、そのふち
    plain = (~off & ~cover).astype(np.float32)
    shade = cv2.GaussianBlur(a.astype(np.float32) * plain[..., None], (0, 0), 14) + _paper(a).astype(np.float32) * 1e-3
    out = np.where(keep[..., None], a, shade / (cv2.GaussianBlur(plain, (0, 0), 14)[..., None] + 1e-3))
    if not ink.any():
        return None
    x, y, w, h = cv2.boundingRect(ink.astype(np.uint8))
    p = round(BOARD_PAD * max(w, h))
    wide = cv2.copyMakeBorder(np.clip(out, 0, 255).astype(np.uint8), p, p, p, p, cv2.BORDER_CONSTANT,
                              value=[int(v) for v in _paper(a)])
    return wide[y:y + h + 2 * p, x:x + w + 2 * p]   # 字の周りに同じ幅の紙


SIDE_WIDE = 0.9   # 切り抜き枠を、頭の幅のこの倍だけ左右に広げる（肩とメガネのつるまで）
SIDE_UP = 0.5     # 頭の高さのこの倍だけ上に広げる
SIDE_DOWN = 2.2   # 頭の下から、頭の高さのこの倍まで（胸まで）


def same_place(cands: list[dict]) -> list[dict]:
    """顔がいつもの場所にある候補だけ（真ん中の値から頭1つ分より離れた物を外す）。

    切り抜き枠は候補ぜんぶの頭が入る四角なので、引きの絵や、書くために乗り出したコマが1枚あるだけで、
    枠がほかの全部のコマに合わなくなる（第2回の素材を自動で通したとき、左の8枚が全部切れた）。"""
    if len(cands) < 3:
        return cands
    b = np.array([c["box"] for c in cands], dtype=float)
    mid = np.column_stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2])
    wide = np.median(b[:, 2] - b[:, 0])
    off = np.abs(mid - np.median(mid, axis=0)).max(axis=1)
    return [c for c, d in zip(cands, off, strict=True) if d <= wide] or cands


def thumb_sides(left: list[dict], right: list[dict], source_size: tuple[int, int],
                pic: list[int] | None = None) -> dict:
    """サムネの左右の人の切り抜き枠（source の画素・[左, 上, 右, 下]）を、候補のコマの頭の位置から決める。

    第2回は第1回の枠（SIDES）のままで美麗さん側が背景だけになり、作り直した枠でも上野先生のメガネが端で切れた
    （12-17 北原さん「右顔、特にメガネが切れている」）。候補ぜんぶの頭が入る四角に、頭の幅の SIDE_WIDE 倍を
    左右に足す。相手の側には入らない（二人の頭の間の真ん中まで）。pic（frame_of の絵のある所）があれば、
    黒い縁には入れない（縁が頭の上に入ると「上で切れ」に見える）。"""
    heads = {k: [head_box(c["box"]) for c in cands] for k, cands in (("left", left), ("right", right))}
    if not heads["left"] or not heads["right"]:
        raise VisionError("サムネの候補が片側にありません（地図に二人の顔が無い）")
    mid = (max(h[2] for h in heads["left"]) + min(h[0] for h in heads["right"])) / 2
    k = source_size[0] / W
    px0, py0, px1, py1 = pic or (0, 0, W, H)
    out = {}
    for side, hs in heads.items():
        hw = float(np.median([h[2] - h[0] for h in hs]))
        hh = float(np.median([h[3] - h[1] for h in hs]))
        a, b = min(h[0] for h in hs) - SIDE_WIDE * hw, max(h[2] for h in hs) + SIDE_WIDE * hw
        if side == "left":
            a, b = max(float(px0), a), min(b, mid)
        else:
            a, b = max(a, mid), min(float(px1), b)
        top = max(float(py0), min(h[1] for h in hs) - SIDE_UP * hh)
        bottom = min(float(py1), max(h[3] for h in hs) + SIDE_DOWN * hh)
        out[side] = [round(a * k), round(top * k), round(b * k), round(bottom * k)]
    return out


def thumb_spec(left: list[dict], right: list[dict]) -> dict:
    """thumbnail.py の --options が読める形（記号 → 時刻）。"""
    return {"left": {f"L{i + 1}": c["t"] for i, c in enumerate(left)},
            "right": {f"R{i + 1}": c["t"] for i, c in enumerate(right)}}


# ---- 目で確かめる一覧 ----

def sheet(video: Path, m: dict, at: float, seconds: float, out: Path, zones: list[list[int]] | None = None,
          card=None, cols: int = 4) -> Path:
    """区間のコマを1秒ごとに並べ、測った頭（緑）と頭の来る所（赤）、置いた飾りを重ねた一覧を作る。"""
    import cv2
    zones = head_zones(m, at, seconds) if zones is None else zones
    tiles = []
    over = None
    if card is not None:
        over = np.asarray(card.convert("RGBA").resize((640, 360)))
    for t, bgr in frames(video, 1.0, width=640, start=at, seconds=seconds):
        im = bgr.copy()
        if over is not None:
            al = over[..., 3:4] / 255.0
            im = (im * (1 - al) + over[..., 2::-1] * al).astype(np.uint8)
        near = min(m["frames"], key=lambda r: abs(r["t"] - t))
        for f in near["faces"]:
            x0, y0, x1, y1 = (v // 2 for v in head_box(f["box"], f.get("marks")))
            cv2.rectangle(im, (x0, y0), (x1, y1), (60, 220, 60), 2)
        for z in zones:
            cv2.rectangle(im, (z[0] // 2, z[1] // 2), (z[2] // 2, z[3] // 2), (60, 60, 235), 1)
        cv2.putText(im, f"{t:.1f}s", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        tiles.append(im)
    if not tiles:
        raise VisionError("この区間にコマがありません")
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    grid = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), grid)
    return out


# ---- コマンド ----

def _body(spec: dict) -> list[tuple[float, str]]:
    from backend.program_package import chapters as ch
    return ch.parse(Path(spec["package"]).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="映像を見る目: 顔と頭を測り、飾りの置き場を決める")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="動画を見て地図を作る")
    s.add_argument("video")
    s.add_argument("--out", required=True)
    s.add_argument("--fps", type=float, default=2.0)
    s.add_argument("--start", type=float, default=0.0)
    s.add_argument("--seconds", type=float)
    s.add_argument("--expr", action="store_true", help="顔ごとに表情も測る（サムネの候補用・CPU・0円）")
    for name, text in (("place", "飾りを置き直した案を出す"), ("check", "飾りが頭に掛かる所を出す")):
        s = sub.add_parser(name, help=text)
        s.add_argument("spec")
        s.add_argument("--map", required=True)
        if name == "place":
            s.add_argument("--write", action="store_true", help="指定ファイルを書き換える")
    s = sub.add_parser("thumbs", help="サムネの人物コマの候補を出す")
    s.add_argument("--map", required=True)
    s.add_argument("-n", type=int, default=12)
    s.add_argument("--spec", help="候補を thumbnail.py --options が読める形で書き出す先（JSON）")
    s.add_argument("--learned", help="二択で学んだ重み（thumb_pick learn の出力。人の側ごと）")
    s.add_argument("--from", dest="body_from", type=float, default=0.0, help="本編の始まり（秒）。OP を外す")
    s.add_argument("--to", dest="body_to", type=float, help="本編の終わり（秒）。ED を外す")
    s = sub.add_parser("sheet", help="測った結果をコマの一覧に重ねる")
    s.add_argument("video")
    s.add_argument("--map", required=True)
    s.add_argument("--at", type=float, required=True)
    s.add_argument("--seconds", type=float, default=8.0)
    s.add_argument("--out", required=True)
    s = sub.add_parser("pop-ratio", help="スクショ1枚から名前の字と顔の高さの比を測る（番組の型の size_by_face 用）")
    s.add_argument("still")
    s.add_argument("--name", required=True, help="画面に出ている名前（同じ字で描いた見本と比べる）")
    s.add_argument("--lines", nargs="*", default=[], help="名前の上の肩書きの行")
    a = p.parse_args(argv)
    try:
        if a.cmd == "pop-ratio":
            from PIL import Image
            print(json.dumps(measure_pop_still(Image.open(a.still), a.name, a.lines), ensure_ascii=False))
            return 0
        if a.cmd == "scan":
            m = scan(Path(a.video), a.fps, a.start, a.seconds, progress=True, expr=a.expr)
            Path(a.out).write_text(json.dumps(m, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            found = sum(1 for r in m["frames"] if r["faces"])
            print(f"{a.out}: {len(m['frames'])} コマ（顔あり {found}）・場面の切れ目 {len(cuts(m))}・"
                  f"色紙や作品の区間 {len(board_spans(m))}")
            return 0
        m = load(a.map)
        if a.cmd == "thumbs":
            m = trim(m, a.body_from, a.body_to)
            learned = json.loads(Path(a.learned).read_text(encoding="utf-8")) if a.learned else {}
            got = {side: thumb_candidates(m, side, a.n, weights=(learned.get(side) or {}).get("weights"))
                   for side in ("left", "right")}
            two = pairs(got["left"], got["right"])
            if two:
                print("二人とも: " + " ".join(f"{x['t']:.1f}+{y['t']:.1f}" for x, y in two))
            for side, name in (("left", "左"), ("right", "右")):
                print(f"{name}: " + " ".join(f"{c['t']:.1f}({c['score']:.2f})" for c in got[side]))
            boards = board_candidates(m)
            if boards:
                print("作品: " + " ".join(f"{c['t']:.1f}" for c in boards))
            if a.spec:
                Path(a.spec).write_text(json.dumps(thumb_spec(got["left"], got["right"]), ensure_ascii=False, indent=2)
                                        + "\n", encoding="utf-8")
                print(f"書き出しました: {a.spec}")
            return 0
        if a.cmd == "sheet":
            print(sheet(Path(a.video), m, a.at, a.seconds, Path(a.out)))
            return 0
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        if a.cmd == "check":
            found = check(spec, m, _body(spec))
            for b in found:
                print(f"{b['level']}: {b['label']}（{b['at']} 秒）{b.get('why') or b['hits']}")
            bad = [b for b in found if b["level"] in STOP_LEVELS]
            print("頭にも黒い縁にも掛かる飾りはありません" if not bad else f"掛かる {len(bad)} 件")
            return 1 if bad else 0
        r = place(spec, m, _body(spec))
        for c in r["changes"]:
            print("変更: " + c)
        for u in r["unplaced"]:
            print("未決: " + u)
        if not r["changes"] and not r["unplaced"]:
            print("変更なし（いまの置き場で頭に掛からない）")
        if a.write and r["changes"]:
            Path(a.spec).write_text(json.dumps(r["spec"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"書き換えました: {a.spec}")
        return 1 if r["unplaced"] else 0
    except VisionError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
