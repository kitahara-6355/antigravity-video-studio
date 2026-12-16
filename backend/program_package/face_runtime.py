"""顔と表情を測る道具を、入っている物に合わせて選ぶ（cv2 が無くても動く・AI の API は呼ばない・0円）。

`vision.py` の `Eye`（顔）と `Expr`（表情）は OpenCV（cv2）で動く。cv2 が入っていない環境（クラウドの
作業場など）でも同じ形の結果を出せるように、ここに onnxruntime と numpy だけで動く版を置く。

選ぶ順番（`tools()`）:

1. cv2 が入っていれば `vision.Eye` / `vision.Expr`（これまでどおり）
2. cv2 が無く onnxruntime があれば `OnnxEye` / `OnnxExpr`（同じモデルのファイルを同じ前処理で読む）
3. どちらも無いか、モデルのファイルが無ければ「なし」。呼ぶ側は明るさと鮮明さだけで選ぶ簡易版に落ちる

モデルは OpenCV Zoo の公開モデル（顔: YuNet・MIT、表情: MobileFaceNet の表情認識・Apache 2.0）。
置き場・出所・SHA256 は `models/README.md`（台帳）。`check_models()` で中身が台帳どおりかを確かめる。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from backend.program_package import vision as v

# 台帳（models/README.md）と同じ値。ファイルが差し替わっていたら使わない
MODEL_SHA256 = {
    v.MODEL.name: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    v.EXPR_MODEL.name: "4f61307602fc089ce20488a31d4e4614e3c9753a7d6c41578c854858b183e1a9",
}
YUNET_SIZE = 640          # YuNet の ONNX は入力が 640x640 に固定
STRIDES = (8, 16, 32)
NMS_IOU = 0.3
TOP_K = 50


# ---- 台帳 ----

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_models(models: dict[str, Path] | None = None) -> dict[str, str]:
    """モデルごとに "ok"・"missing"（無い）・"mismatch"（台帳と中身が違う）。"""
    models = models or {v.MODEL.name: v.MODEL, v.EXPR_MODEL.name: v.EXPR_MODEL}
    out = {}
    for name, path in models.items():
        if not path.exists():
            out[name] = "missing"
        else:
            out[name] = "ok" if sha256(path) == MODEL_SHA256.get(name) else "mismatch"
    return out


# ---- numpy だけでする画像の下ごしらえ（cv2 と同じ計算） ----

def gray(bgr: np.ndarray) -> np.ndarray:
    """cv2.COLOR_BGR2GRAY と同じ重み（0.299 R + 0.587 G + 0.114 B）。"""
    b, g, r = (bgr[..., i].astype(np.float32) for i in range(3))
    return np.clip(np.rint(0.114 * b + 0.587 * g + 0.299 * r), 0, 255).astype(np.uint8)


def laplacian_var(g: np.ndarray) -> float:
    """cv2.Laplacian(g, CV_64F).var() と同じ（3x3 の十字・端は反射）。ぼけているほど小さい。"""
    p = np.pad(g.astype(np.float64), 1, mode="reflect")
    lap = p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:] - 4 * p[1:-1, 1:-1]
    return float(lap.var())


def similarity(src: np.ndarray, dst: np.ndarray) -> np.ndarray | None:
    """src の点を dst の点へ写す相似変換（回転・拡大・平行移動）の 2x3 行列。最小二乗（Umeyama）。"""
    src, dst = np.asarray(src, np.float64), np.asarray(dst, np.float64)
    ms, md = src.mean(0), dst.mean(0)
    s0, d0 = src - ms, dst - md
    var = (s0 ** 2).sum() / len(src)
    if var < 1e-9:
        return None
    cov = d0.T @ s0 / len(src)
    u, d, vt = np.linalg.svd(cov)
    sign = np.eye(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[1, 1] = -1
    rot = u @ sign @ vt
    scale = float((d * np.diag(sign)).sum() / var)
    m = np.zeros((2, 3))
    m[:, :2] = scale * rot
    m[:, 2] = md - scale * rot @ ms
    return m


def warp_affine(img: np.ndarray, m: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """cv2.warpAffine(img, m, size) と同じ向きの写し（双線形・外は黒）。size は (横, 縦)。"""
    w, h = size
    a = np.vstack([m, [0, 0, 1]])
    inv = np.linalg.inv(a)[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    sx = inv[0, 0] * xs + inv[0, 1] * ys + inv[0, 2]
    sy = inv[1, 0] * xs + inv[1, 1] * ys + inv[1, 2]
    x0, y0 = np.floor(sx).astype(int), np.floor(sy).astype(int)
    fx, fy = (sx - x0)[..., None], (sy - y0)[..., None]
    ih, iw = img.shape[:2]
    src = img.astype(np.float64).reshape(ih, iw, -1)

    def at(yy, xx):
        ok = (xx >= 0) & (xx < iw) & (yy >= 0) & (yy < ih)
        out = src[np.clip(yy, 0, ih - 1), np.clip(xx, 0, iw - 1)]
        return out * ok[..., None]

    val = (at(y0, x0) * (1 - fx) * (1 - fy) + at(y0, x0 + 1) * fx * (1 - fy)
           + at(y0 + 1, x0) * (1 - fx) * fy + at(y0 + 1, x0 + 1) * fx * fy)
    out = np.clip(np.rint(val), 0, 255).astype(np.uint8)
    return out.reshape(h, w) if img.ndim == 2 else out


def area_resize(g: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """縮める（各画素は元の四角の平均）。size は (横, 縦)。割り切れない分は端を捨てる。"""
    w, h = size
    ky, kx = g.shape[0] // h, g.shape[1] // w
    g = g[:ky * h, :kx * w].astype(np.float64)
    return np.rint(g.reshape(h, ky, w, kx).mean((1, 3))).astype(np.uint8)


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float = NMS_IOU, top_k: int = TOP_K) -> list[int]:
    """重なった検出のうち、点の高い1つだけを残す。boxes は (x, y, w, h)。"""
    order = list(np.argsort(-scores))
    keep: list[int] = []
    while order and len(keep) < top_k:
        i = order.pop(0)
        keep.append(int(i))
        x0, y0, w0, h0 = boxes[i]
        rest = []
        for j in order:
            x1, y1, w1, h1 = boxes[j]
            ix = max(0.0, min(x0 + w0, x1 + w1) - max(x0, x1))
            iy = max(0.0, min(y0 + h0, y1 + h1) - max(y0, y1))
            inter = ix * iy
            union = w0 * h0 + w1 * h1 - inter
            if union <= 0 or inter / union <= iou:
                rest.append(j)
        order = rest
    return keep


def decode_yunet(outs: dict[str, np.ndarray], size: int = YUNET_SIZE, min_score: float = v.MIN_SCORE) -> np.ndarray:
    """YuNet（2023mar）の出力を、(x, y, w, h, 5点の x y ×5, 点) の行にする。座標は入力（size 四方）の画素。

    OpenCV の FaceDetectorYN と同じ読み方: 点 = √(cls × obj)、中心 = (列 + dx) × stride、
    幅・高さ = exp(dw) × stride、5点 = (列 + kx) × stride。
    """
    rows = []
    for s in STRIDES:
        cols = size // s
        cls = np.clip(outs[f"cls_{s}"].reshape(-1), 0, 1)
        obj = np.clip(outs[f"obj_{s}"].reshape(-1), 0, 1)
        score = np.sqrt(cls * obj)
        idx = np.where(score >= min_score)[0]
        if not len(idx):
            continue
        bb = outs[f"bbox_{s}"].reshape(-1, 4)[idx]
        kp = outs[f"kps_{s}"].reshape(-1, 10)[idx]
        r, c = (idx // cols).astype(np.float32), (idx % cols).astype(np.float32)
        cx, cy = (c + bb[:, 0]) * s, (r + bb[:, 1]) * s
        w, h = np.exp(bb[:, 2]) * s, np.exp(bb[:, 3]) * s
        marks = np.empty_like(kp)
        marks[:, 0::2] = (kp[:, 0::2] + c[:, None]) * s
        marks[:, 1::2] = (kp[:, 1::2] + r[:, None]) * s
        rows.append(np.column_stack([cx - w / 2, cy - h / 2, w, h, marks, score[idx]]))
    if not rows:
        return np.zeros((0, 15), np.float32)
    det = np.vstack(rows)
    return det[nms(det[:, :4], det[:, -1])]


def _session(path: Path):
    import onnxruntime as ort
    opt = ort.SessionOptions()
    opt.log_severity_level = 3  # 古い書き出しのモデルに出る注意書きを黙らせる
    return ort.InferenceSession(str(path), opt, providers=["CPUExecutionProvider"])


class OnnxEye:
    """vision.Eye と同じ形（box・score・marks、1280x720 の座標）を返す、cv2 の要らない顔検出。"""

    def __init__(self, min_score: float = v.MIN_SCORE, model: Path = v.MODEL):
        if not model.exists():
            raise v.VisionError(f"顔検出のモデルがありません: {model}")
        self.sess = _session(model)
        self.name = self.sess.get_inputs()[0].name
        self.min_score = min_score

    def faces(self, bgr: np.ndarray) -> list[dict]:
        h, w = bgr.shape[:2]
        k = YUNET_SIZE / max(w, h)          # 長い辺を 640 にそろえ、残りは黒で埋める（形を崩さない）
        nw, nh = max(1, round(w * k)), max(1, round(h * k))
        canvas = np.zeros((YUNET_SIZE, YUNET_SIZE, 3), np.uint8)
        from PIL import Image
        canvas[:nh, :nw] = np.asarray(Image.fromarray(np.ascontiguousarray(bgr)).resize((nw, nh), Image.BILINEAR))
        blob = canvas.astype(np.float32).transpose(2, 0, 1)[None]  # BGR のまま・0〜255（OpenCV と同じ）
        names = [o.name for o in self.sess.get_outputs()]
        outs = dict(zip(names, self.sess.run(None, {self.name: blob}), strict=True))
        out = []
        for d in decode_yunet(outs, min_score=self.min_score):
            x, y, fw, fh = (float(t) / k for t in d[:4])
            if not (0.03 * h <= fh <= 0.7 * h):  # vision.Eye と同じ: 小さすぎる・大きすぎるものは顔とみなさない
                continue
            q = v.W / w
            out.append({
                "box": [round(x * q), round(y * q), round((x + fw) * q), round((y + fh) * q)],
                "score": round(float(d[-1]), 3),
                "marks": [round(float(t) / k * q) for t in d[4:14]],
            })
        return sorted(out, key=lambda f: f["box"][0])


class OnnxExpr:
    """vision.Expr と同じ形（logit・sharp・eyes・low）を返す、cv2 の要らない表情の測り方。"""

    def __init__(self, model: Path = v.EXPR_MODEL):
        if not model.exists():
            raise v.VisionError(f"表情のモデルがありません: {model}")
        self.sess = _session(model)
        self.name = self.sess.get_inputs()[0].name
        self.ref = np.array(v.ALIGN, np.float64)

    def measure(self, bgr: np.ndarray, face: dict) -> dict | None:
        k = bgr.shape[1] / v.W
        pts = np.array([t * k for t in face["marks"]], np.float64).reshape(5, 2)
        m = similarity(pts, self.ref)
        if m is None:
            return None
        big = warp_affine(bgr, m, (112, 224))          # 顔の下（あご〜胸）まで
        rgb = big[:112, :, ::-1].astype(np.float32) / 255
        logit = self.sess.run(None, {self.name: ((rgb - 0.5) / 0.5).transpose(2, 0, 1)[None]})[0][0]
        g = gray(big)
        eyes = [float(g[int(y) - 6:int(y) + 7, int(x) - 10:int(x) + 11].std()) for x, y in v.ALIGN[:2]]
        low = area_resize(g[104:200], (14, 12))
        return {"logit": [round(float(x), 3) for x in logit],
                "sharp": round(laplacian_var(g[:112]), 1),
                "eyes": [round(x, 2) for x in eyes],
                "low": low.tobytes().hex()}


def tools(expr: bool = True):
    """(顔の道具, 表情の道具, 名前)。名前は "cv2"・"onnxruntime"・"none"。

    モデルが無い・台帳と違う・どの実行の道具も無いときは (None, None, "none")。表情のモデルだけが
    無いときは表情を None にする（顔の形だけで選ぶ）。
    """
    state = check_models()
    if state.get(v.MODEL.name) != "ok":
        return None, None, "none"
    want_expr = expr and state.get(v.EXPR_MODEL.name) == "ok"
    try:
        import cv2  # noqa: F401
        return v.Eye(), (v.Expr() if want_expr else None), "cv2"
    except ImportError:
        pass
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return None, None, "none"
    return OnnxEye(), (OnnxExpr() if want_expr else None), "onnxruntime"
