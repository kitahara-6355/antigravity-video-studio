# 顔検出のモデル

`face_detection_yunet_2023mar.onnx`（232,589 バイト・md5 `4ae92eeb150c82ce15ac80738b3b8167`）

- SHA256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`

- 出所: OpenCV Zoo の YuNet（https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet ）
- ライセンス: MIT（Copyright (c) 2020 Shiqi Yu）
- 使う所: `backend/program_package/vision.py`（`cv2.FaceDetectorYN`）。cv2 が無い所では `face_runtime.py` の `OnnxEye`（onnxruntime・入力 640x640 に余白を足してそろえる）。CPU で動く。課金なし
- 取得日: 2026-11-10

# 表情のモデル

`facial_expression_recognition_mobilefacenet_2022july.onnx`（4,791,892 バイト・md5 `0c6cf217e1efdd7e7ec436831a932451`）

- SHA256: `4f61307602fc089ce20488a31d4e4614e3c9753a7d6c41578c854858b183e1a9`

- 出所: OpenCV Zoo の表情認識（https://github.com/opencv/opencv_zoo/tree/main/models/facial_expression_recognition ）
- ライセンス: Apache 2.0
- 出力は7種（angry・disgust・fearful・happy・neutral・sad・surprised）。index 3 が笑顔
- 使う所: `backend/program_package/vision.py` の `Expr`（`scan --expr`）。cv2 が無い所では `face_runtime.py` の `OnnxExpr`（numpy で同じ相似変換・同じ前処理）。YuNet の5点で顔を 112x112 にそろえてから入れる。CPU で動く。課金なし
- 取得日: 2026-11-15

# 確かめ方と取り直し方

- 中身が台帳どおりか: `python -c "from backend.program_package import face_runtime as fr; print(fr.check_models())"`
  （SHA256 が違うファイルは使わない。そのときは簡易版に落ちる）
- 消えたときの取り直し（OpenCV Zoo の公開リポジトリから。Git LFS の実体を取る）:

  ```
  curl -L -o backend/program_package/models/face_detection_yunet_2023mar.onnx \
    https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
  curl -L -o backend/program_package/models/facial_expression_recognition_mobilefacenet_2022july.onnx \
    https://github.com/opencv/opencv_zoo/raw/main/models/facial_expression_recognition/facial_expression_recognition_mobilefacenet_2022july.onnx
  sha256sum backend/program_package/models/*.onnx   # 上の SHA256 と同じこと
  ```
