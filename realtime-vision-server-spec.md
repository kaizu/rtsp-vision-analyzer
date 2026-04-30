# リアルタイム映像解析サーバー — 仕様兼設計書

本書は、ネットワークIPカメラ Tapo C232 の映像をリアルタイムで解析し、状態確率を時系列の数値ストリームとして配信するサーバー、およびその設定と可視化を行うWebアプリの、**PoCとしての実装に必要な仕様と設計を1冊にまとめたもの**です。

---

## 1. プロジェクト概要

### 1.1 目的

Tapo C232 から流れてくる映像ストリームをリアルタイムに解析し、解析結果（実数値）を時系列ストリームとしてクライアントに配信するサーバーを構築する。本PoCでは、解析の代表例として「事前登録した複数の基準画像（各監視状態を表す画像）と現在のフレーム上の指定矩形領域（ROI）との類似度から、各状態にいる確率を独立に推定する」処理を実装する。

同一プロセスのWebアプリにおいて、以下を完結して行えること：

- 映像のリアルタイムプレビュー
- ROI（解析対象矩形）の指定
- 基準画像（状態画像）の登録
- 状態確率の時系列リアルタイム表示

### 1.2 PoCとしての制約と方針

- **軽量・最小依存**を最優先する。
- 永続化ストレージ（DB）は使わない。設定はTOMLファイル、基準画像はPNGファイルで保存する。
- 解析手法は1種類に固定する（MobileNetV3-Small 特徴量 + cosine類似度）。
- 時系列はオンメモリのみ。保持期間は設定ファイルで指定（既定1時間）。
- フロントエンドはビルドツールを使わず、単一HTML + バニラJS + CDN配信のチャートライブラリで実装する。
- 単一プロセス（`uvicorn` 一発）で全機能が立ち上がること。
- 利用範囲は同一LAN内のみ。本PoCでは認証は実装しない。
- 対象カメラは1台（コードは将来複数台に拡張可能な構造を残すが、本PoCでは1台で動作確認する）。

### 1.3 想定環境

- OS: Linux / macOS / Windows いずれも可
- Python 3.11以上（`tomllib` 標準利用のため）
- CPUのみで動作（GPU不要）
- カメラとサーバーが同一LANに存在

---

## 2. 全体構成

### 2.1 アーキテクチャ図

```
            ┌──────────────────────────────────────────────┐
[Tapo C232]─┤ FastAPI プロセス (uvicorn 1個)               │
   RTSP    │                                              │
           │  ┌─────────────┐                             │
           │  │ CameraWorker│  ← 別スレッド               │
           │  │ (OpenCV)    │     RTSP取り込み・最新フレ   │
           │  └──────┬──────┘     ーム保持                │
           │         │                                    │
           │         ▼                                    │
           │  ┌─────────────┐                             │
           │  │ AnalysisLoop│  ← asyncio タスク           │
           │  │ (MobileNet) │     1〜5Hz で解析実行       │
           │  └──────┬──────┘                             │
           │         │                                    │
           │         ▼                                    │
           │  ┌─────────────┐  ┌──────────────┐           │
           │  │ RingBuffer  │  │ Subscribers  │           │
           │  │ (deque)     │  │ (WS clients) │           │
           │  └─────────────┘  └──────────────┘           │
           │                                              │
           │  ┌─────────────────────────────────────────┐ │
           │  │ HTTP Routes                             │ │
           │  │  GET  /              静的SPA            │ │
           │  │  GET  /api/config    設定取得           │ │
           │  │  POST /api/config    設定更新           │ │
           │  │  POST /api/references/{state}  登録/更新│ │
           │  │  DEL  /api/references/{state}  削除     │ │
           │  │  GET  /api/history   履歴一括取得       │ │
           │  │  GET  /preview.mjpg  MJPEG映像          │ │
           │  │  WS   /ws/metrics    数値ストリーム     │ │
           │  └─────────────────────────────────────────┘ │
           └──────────────────────────────────────────────┘
                              │ HTTP/WS
                              ▼
           ┌──────────────────────────────────────────────┐
           │ ブラウザ (同一LAN内)                          │
           │  - 映像プレビュー (<img> でMJPEG受信)        │
           │  - Canvas で ROI 矩形をドラッグ指定          │
           │  - 基準画像のアップロード/現フレーム切出登録 │
           │  - uPlot による状態確率のリアルタイム時系列  │
           │  - 状態ごとの閾値・温度のスライダー調整       │
           └──────────────────────────────────────────────┘
```

### 2.2 データフロー

1. `CameraWorker` が RTSP から連続的にフレームを読み出し、最新の1枚だけを共有領域に保持する（古いフレームは捨てる）。
2. `AnalysisLoop` が一定間隔（既定3Hz）で起き、最新フレームを取り、ROIを切り出す。
3. ROI を MobileNetV3-Small に通して特徴ベクトル（576次元、L2正規化済み）を得る。
4. 事前にキャッシュしてある各基準画像の特徴ベクトルとの cosine 類似度を計算する。
5. 各状態のキャリブレーションパラメータ（閾値・温度）で sigmoid を適用し、独立な確率 `p_i` を得る。さらに `p_none = ∏(1 − p_i)` を計算する。
6. 結果を時刻と共に `RingBuffer` に追記し、すべての WebSocket 購読者にプッシュする。
7. ブラウザは WebSocket で受信した値を uPlot に追記表示する。

---

## 3. 機能仕様

### 3.1 カメラからの映像取り込み

- **プロトコル**: RTSP
- **URL形式**: `rtsp://<user>:<pass>@<ip>:554/stream1`（高画質）または `/stream2`（低画質）
- **前提**: Tapo アプリで「カメラアカウント」を作成し、ユーザー名とパスワードを設定済みであること。
- **解析用には `stream2`（低解像度）を推奨**。プレビューも同じストリームを使い回す。
- **再接続**: 取り込みが切断された場合、指数バックオフで自動再接続する（初期1秒、最大30秒）。
- **フレーム保持方針**: 最新フレーム1枚だけを `threading.Lock` 保護下のスロットに保持。解析側は pull型で取りに行く。これにより取り込み速度と解析速度が独立する。

### 3.2 解析（状態確率の推定）

#### 3.2.1 採用手法

**MobileNetV3-Small（torchvision、ImageNet事前学習）の分類ヘッド除去版を特徴抽出器として使用し、cosine類似度で基準画像と比較する。**

選定理由：
- 依存が `torch` と `torchvision` のみで済み、追加の重量級パッケージが不要。
- モデルサイズ約10MB、CPU推論は1画像あたり概ね20ms（環境による）。本PoCの1〜5Hzに余裕で対応可能。
- 実装コードが短く読みやすい。
- ImageNet特徴は照明や微小な位置ずれに対してそれなりに頑健。

#### 3.2.2 アルゴリズム

1. **基準画像の前処理（登録時に1回実行、以後キャッシュ）**:
   - 画像を読み込み、224×224にリサイズ、ImageNetの平均/分散で正規化。
   - MobileNetV3-Small に通して576次元の特徴ベクトルを得る。
   - L2正規化して保存（cosine類似度を内積で計算するため）。
2. **各解析tick（毎フレームではなく一定レート）**:
   - 最新フレームを取得し、設定されたROIで切り出す。
   - 同様の前処理 → 特徴抽出 → L2正規化。
   - 各基準画像ベクトルとの内積を計算する（= cosine類似度、`[-1, 1]`）。
   - `s_i = (cos_i + 1) / 2` で `[0, 1]` にスケールする。
3. **キャリブレーション**:
   - 状態 `i` ごとに閾値 `θ_i` と温度 `τ_i` を持つ。
   - `p_i = sigmoid((s_i − θ_i) / τ_i)`
   - 既定値: `θ_i = 0.85`, `τ_i = 0.05`（要運用調整、UIから変更可能）。
4. **「どれでもない」確率**:
   - `p_none = ∏(1 − p_i)`
5. **配信**:
   - 各 `p_i` と `p_none`、および参考用の生スコア `s_i` を結果として返す。
   - 確率は softmax で合計1に正規化しないこと（独立な「その状態である確率」として扱う）。

#### 3.2.3 状態数の制約

- 状態数は2〜5を想定する。これを超える場合の挙動は本PoCの範囲外とする。
- 1つの状態にも似ていない場合（全 `p_i` が低く `p_none` が高い）が常に正しく出せること。

### 3.3 ROI（解析対象矩形）

- 1つのカメラに対して**1つのROI**を持つ（PoC範囲）。
- 形式: `{x, y, width, height}`（フレームに対するピクセル座標、整数）。
- ROIはフレームの境界内に収まること。サーバー側でクリップする。
- 登録された基準画像は、登録時のROIサイズで前処理されているため、ROIサイズが変わった場合は基準画像側も再前処理する（実装上は「現フレームから切出して再登録」という運用で対応する）。

### 3.4 基準画像（状態画像）の管理

- 各状態を1枚のPNG画像で表す。
- ファイル名規約: `references/<state_name>.png`
- `<state_name>` は英数字・アンダースコア・ハイフンのみ。最大32文字。
- 登録方法は2種類:
  1. **ファイルアップロード**: ブラウザからPNG/JPEGファイルを送信する。
  2. **現フレームの切り出し登録**: 現在のフレームを現在のROIで切り出し、状態名を指定して保存する。これがPoCの主用途。
- 削除も可能。
- 登録/削除のたびに、サーバーは特徴ベクトルキャッシュを再構築する。

### 3.5 時系列の保持と配信

- **保持方式**: プロセス内メモリ（`collections.deque(maxlen=N)`）。
- **保持期間**: 設定ファイルの `history_seconds`（既定3600秒 = 1時間）。
- **格納要素1件**:
  ```json
  {
    "ts": 1730000000.123,            // UNIX秒（小数）
    "scores": {"state_a": 0.71, "state_b": 0.42, "...": "..."},   // 生のスケール済み類似度
    "probs":  {"state_a": 0.93, "state_b": 0.10, "...": "..."},   // キャリブレーション後の独立確率
    "p_none": 0.06
  }
  ```
- **WebSocket配信**: 新しい結果が出るたびに上記JSONを全購読者に送信する。
- **履歴一括取得**: ブラウザ初回接続時、`GET /api/history` で全履歴を一度に取得しチャートに流し込む。その後はWebSocketの差分のみ追加していく。

### 3.6 映像プレビュー

- **方式**: MJPEG over HTTP（`multipart/x-mixed-replace`）。
- **エンドポイント**: `GET /preview.mjpg`
- **フレームレート**: サーバー側で間引いて約10fps程度に絞る（帯域節約）。
- **解像度**: 元の解像度のまま。必要なら設定で縮小可能とする。
- **ブラウザ側**: `<img src="/preview.mjpg">` だけで表示できる。
- **ROIエディタ**: `<img>` の上に同サイズの `<canvas>` を絶対配置で重ね、マウスドラッグで矩形を描画。座標系は画像の自然解像度に変換してサーバーに送る。

---

## 4. データモデル

### 4.1 設定ファイル `config.toml`

```toml
[camera]
# Tapo C232 のRTSP URL
url = "rtsp://tapo_user:tapo_pass@192.168.1.50:554/stream2"
# 取り込み失敗時の再接続最大遅延(秒)
reconnect_max_delay = 30.0

[analysis]
# 解析実行レート (Hz)
rate_hz = 3.0
# ROI (左上x, 左上y, 幅, 高さ) ピクセル単位
roi = { x = 0, y = 0, width = 320, height = 240 }

[history]
# オンメモリ履歴の保持秒数
seconds = 3600

[preview]
# プレビューMJPEGのフレームレート上限
fps = 10

# 状態ごとのキャリブレーション
# state名はPNGファイル名と一致させる
[states.state_a]
threshold = 0.85
temperature = 0.05

[states.state_b]
threshold = 0.85
temperature = 0.05

[server]
host = "0.0.0.0"
port = 8000
```

- 起動時にこのファイルを読み込む。
- `POST /api/config` で書き換え可能。サーバーは設定の変更を検知してROI・閾値などを反映する。
- 基準画像の追加/削除は別エンドポイントで行うが、`config.toml` の `[states.<name>]` セクションも同期して追記/削除される。

### 4.2 基準画像ストア

- ディレクトリ: `references/`
- ファイル: `<state_name>.png`（PNG固定。アップロード時に変換する）
- メタデータは別途持たない（ファイル存在 = 登録、ファイル名 = 状態名）。

### 4.3 サーバー内部状態

| 名前 | 型 | 説明 |
|---|---|---|
| `latest_frame` | `np.ndarray | None` | 最新フレーム1枚（BGR）。スレッドセーフに参照。 |
| `references` | `dict[str, torch.Tensor]` | 状態名 → L2正規化済み特徴量。 |
| `history` | `collections.deque` | 結果履歴。`maxlen` は `rate_hz × history_seconds` から算出。 |
| `subscribers` | `set[WebSocket]` | 接続中のWS。 |
| `config` | `Config` | TOMLから読んだ設定のPydanticモデル。 |

---

## 5. API仕様

### 5.1 REST

#### `GET /api/config`
現在の `config.toml` の内容をJSONで返す。

#### `POST /api/config`
リクエストボディに変更後の設定全体（または部分）を渡す。サーバーは検証→反映→ファイル書き戻し。

リクエスト例:
```json
{
  "analysis": { "roi": { "x": 100, "y": 80, "width": 200, "height": 200 } },
  "states": { "state_a": { "threshold": 0.9, "temperature": 0.04 } }
}
```

#### `POST /api/references/{state_name}`
基準画像を登録または更新する。次の2モードを `mode` クエリで切り替える：

- `mode=upload`: マルチパートでファイルを送る。
- `mode=current`: 現在のフレームを現在のROIで切り出して保存する（リクエストボディ不要）。

新規登録時、`config.toml` の `[states.<name>]` も既定値で追加する。

#### `DELETE /api/references/{state_name}`
基準画像と `[states.<name>]` セクションを削除する。

#### `GET /api/references`
登録済み状態の一覧を返す。
```json
{ "states": ["state_a", "state_b"] }
```

#### `GET /api/references/{state_name}/image`
登録済みの基準画像PNGをそのまま返す（プレビュー表示用）。

#### `GET /api/history`
オンメモリ履歴を全件返す。
```json
{
  "items": [
    { "ts": 1730000000.0, "probs": { ... }, "scores": { ... }, "p_none": 0.05 },
    "..."
  ]
}
```

### 5.2 WebSocket `/ws/metrics`

接続するとサーバーが以下のJSONを解析tickごとに送信する。クライアントからの送信は不要（接続維持のみ）。

```json
{
  "ts": 1730000000.123,
  "scores": { "state_a": 0.74, "state_b": 0.31 },
  "probs":  { "state_a": 0.91, "state_b": 0.08 },
  "p_none": 0.09
}
```

### 5.3 映像プレビュー `GET /preview.mjpg`

`Content-Type: multipart/x-mixed-replace; boundary=frame` で連続したJPEGフレームを返す。`<img src="/preview.mjpg">` で直接表示できる。

---

## 6. プロジェクト構成

```
realtime-vision-server/
├── pyproject.toml
├── config.toml                 # 設定（起動時に読み込み）
├── references/                 # 基準画像 PNG (state名.png)
│   └── .gitkeep
├── server/
│   ├── __init__.py
│   ├── main.py                 # FastAPI アプリのエントリポイント
│   ├── config.py               # tomllib で読み書き、Pydantic モデル
│   ├── camera.py               # CameraWorker（OpenCV）
│   ├── analyzer.py             # Analyzer + キャリブレーション
│   ├── ring.py                 # 時系列リングバッファ
│   ├── pipeline.py             # AnalysisLoop（カメラ→解析→配信を束ねる）
│   ├── routes_api.py           # REST エンドポイント
│   ├── routes_ws.py            # WebSocket エンドポイント
│   ├── routes_preview.py       # MJPEG エンドポイント
│   └── static/
│       ├── index.html
│       ├── app.js
│       └── style.css
└── README.md
```

---

## 7. 依存ライブラリ

`pyproject.toml` 抜粋：

```toml
[project]
name = "realtime-vision-server"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "fastapi>=0.110",
  "uvicorn[standard]>=0.27",
  "opencv-python-headless>=4.9",
  "torch>=2.2",
  "torchvision>=0.17",
  "numpy>=1.26",
  "pillow>=10.0",
  "pydantic>=2.6",
  "python-multipart>=0.0.9",   # ファイルアップロード受信用
]
```

フロント側はビルド不要：
- `uPlot` を CDN から `<script>` で読み込む。
- そのほかはバニラJS。

---

## 8. 主要モジュールの実装方針

### 8.1 `server/config.py`

- 起動時に `config.toml` を `tomllib` で読む。
- Pydanticモデルでバリデーション。
- 書き戻しは Python の `tomllib` には書き込み機能がないため、`tomli-w` を追加するか、自前で簡単に文字列化する。**PoCでは自前で十分**（設定構造が浅いため）。

### 8.2 `server/camera.py`

```python
import cv2, threading, time

class CameraWorker:
    def __init__(self, url: str, reconnect_max_delay: float = 30.0):
        self.url = url
        self.reconnect_max_delay = reconnect_max_delay
        self._frame = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self): self._thread.start()
    def stop(self): self._stop.set()

    def get_latest(self):
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def _run(self):
        delay = 1.0
        while not self._stop.is_set():
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                time.sleep(delay)
                delay = min(delay * 2, self.reconnect_max_delay)
                continue
            delay = 1.0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    break
                with self._lock:
                    self._frame = frame
            cap.release()
```

### 8.3 `server/analyzer.py`

```python
from pathlib import Path
import numpy as np
import torch
from torchvision.models import mobilenet_v3_small, MobileNet_V3_Small_Weights
from torchvision.transforms import v2
from PIL import Image

class Analyzer:
    def __init__(self):
        net = mobilenet_v3_small(weights=MobileNet_V3_Small_Weights.DEFAULT)
        net.classifier = torch.nn.Identity()   # 576次元の特徴
        self.net = net.eval()
        self.tf = v2.Compose([
            v2.ToImage(),
            v2.ToDtype(torch.float32, scale=True),
            v2.Resize((224, 224)),
            v2.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])
        self.refs: dict[str, torch.Tensor] = {}

    @torch.no_grad()
    def _embed_bgr(self, img_bgr: np.ndarray) -> torch.Tensor:
        img_rgb = img_bgr[:, :, ::-1]                   # BGR→RGB
        x = self.tf(img_rgb).unsqueeze(0)
        f = self.net(x).squeeze(0)
        return f / f.norm()

    def load_references(self, refs_dir: Path):
        self.refs.clear()
        for p in sorted(refs_dir.glob("*.png")):
            img = np.array(Image.open(p).convert("RGB"))[:, :, ::-1]   # RGB→BGR for consistency
            self.refs[p.stem] = self._embed_bgr(img)

    def update_reference(self, state: str, img_bgr: np.ndarray):
        self.refs[state] = self._embed_bgr(img_bgr)

    def remove_reference(self, state: str):
        self.refs.pop(state, None)

    def similarities(self, roi_bgr: np.ndarray) -> dict[str, float]:
        if not self.refs:
            return {}
        e = self._embed_bgr(roi_bgr)
        return {s: float((e @ ref).item() + 1) / 2 for s, ref in self.refs.items()}
        #            ^ cosine類似度を [0,1] にスケール
```

キャリブレーション関数（同じファイル内に置いて良い）：

```python
import math

def calibrate(scores: dict[str, float],
              params: dict[str, tuple[float, float]]) -> tuple[dict[str, float], float]:
    probs = {}
    for state, s in scores.items():
        theta, tau = params.get(state, (0.85, 0.05))
        probs[state] = 1.0 / (1.0 + math.exp(-(s - theta) / tau))
    p_none = 1.0
    for p in probs.values():
        p_none *= (1.0 - p)
    return probs, p_none
```

### 8.4 `server/ring.py`

```python
from collections import deque
from threading import Lock

class Ring:
    def __init__(self, maxlen: int):
        self._dq = deque(maxlen=maxlen)
        self._lock = Lock()

    def append(self, item: dict):
        with self._lock:
            self._dq.append(item)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return list(self._dq)
```

容量計算は `pipeline.py` 側で `int(rate_hz * history_seconds * 1.2)` 程度を渡す（バッファに少し余裕を持たせる）。

### 8.5 `server/pipeline.py`

```python
import asyncio, time

class AnalysisLoop:
    def __init__(self, camera, analyzer, ring, broadcaster, config_provider):
        self.camera = camera
        self.analyzer = analyzer
        self.ring = ring
        self.broadcaster = broadcaster      # WS購読者にJSONを送るコールバック
        self.cfg = config_provider          # 最新configを返す callable

    async def run(self):
        while True:
            cfg = self.cfg()
            interval = 1.0 / max(cfg.analysis.rate_hz, 0.1)
            await asyncio.sleep(interval)

            frame = self.camera.get_latest()
            if frame is None or not self.analyzer.refs:
                continue
            roi = self._crop(frame, cfg.analysis.roi)
            if roi is None:
                continue

            scores = self.analyzer.similarities(roi)
            params = {s: (st.threshold, st.temperature) for s, st in cfg.states.items()}
            probs, p_none = calibrate(scores, params)
            item = {"ts": time.time(), "scores": scores, "probs": probs, "p_none": p_none}
            self.ring.append(item)
            await self.broadcaster(item)

    @staticmethod
    def _crop(frame, roi):
        h, w = frame.shape[:2]
        x = max(0, min(roi.x, w - 1))
        y = max(0, min(roi.y, h - 1))
        x2 = max(x + 1, min(roi.x + roi.width, w))
        y2 = max(y + 1, min(roi.y + roi.height, h))
        out = frame[y:y2, x:x2]
        return out if out.size else None
```

### 8.6 `server/routes_preview.py`

```python
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
import cv2, asyncio

router = APIRouter()

@router.get("/preview.mjpg")
async def preview(camera_dep, cfg_dep):
    boundary = b"--frame"
    async def gen():
        interval = 1.0 / cfg_dep().preview.fps
        while True:
            frame = camera_dep.get_latest()
            if frame is not None:
                ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok:
                    yield boundary + b"\r\nContent-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n"
            await asyncio.sleep(interval)
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")
```

### 8.7 `server/main.py`（骨組み）

```python
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import asyncio

app = FastAPI()

@app.on_event("startup")
async def startup():
    # 1. config 読み込み
    # 2. CameraWorker 起動
    # 3. Analyzer 初期化 + 基準画像ロード
    # 4. Ring/Broadcaster 初期化
    # 5. AnalysisLoop を asyncio.create_task で起動
    ...

@app.on_event("shutdown")
async def shutdown():
    # CameraWorker 停止 など
    ...

# ルータ登録
# app.include_router(api_router, prefix="/api")
# app.include_router(ws_router)
# app.include_router(preview_router)
app.mount("/", StaticFiles(directory="server/static", html=True), name="static")
```

---

## 9. フロントエンド仕様

### 9.1 画面レイアウト

単一HTMLページに以下のセクションを縦に並べる：

1. **ライブ映像 + ROI エディタ**
   - 中央に MJPEG 表示の `<img>`、その上に同サイズの `<canvas>`。
   - マウスドラッグで矩形を描画。ドラッグ終了時にサーバーへPOST。
   - 現在のROIを矩形で常時表示。
2. **状態管理パネル**
   - 登録済み状態のリスト（基準画像のサムネ + 状態名 + 削除ボタン + 閾値/温度スライダー）。
   - 「現フレームから登録」ボタン: 状態名を入力し、現フレームのROIを基準画像として保存。
   - 「ファイルから登録」ボタン: 状態名とPNG/JPEGファイルを選んで保存。
3. **時系列チャート**
   - uPlot を使い、状態ごとの確率 `p_i` と `p_none` を折れ線で表示。
   - 縦軸 `[0, 1]` 固定。横軸はスクロールせず、最新N分間を表示するスライディングウィンドウ。
   - 各状態の閾値線（参考用）を水平線で重畳できると便利（PoCでは省略可）。

### 9.2 起動時の動作

1. `GET /api/config` で設定取得 → ROI / 状態の初期表示。
2. `GET /api/references` で登録済み状態名取得 → 各状態の `GET /api/references/{name}/image` でサムネ表示。
3. `GET /api/history` で履歴取得 → uPlot に流し込む。
4. `WS /ws/metrics` に接続 → 以後はリアルタイム追記。

### 9.3 ROI 更新フロー

- ドラッグ完了 → 画像自然解像度の座標に変換 → `POST /api/config` でROIだけ送信。
- 成功したら、画面上の表示ROIを新値で再描画する。

---

## 10. 実装手順（推奨）

無理なく動かしながら積み上げるための順序を示す。

1. **足場作り**: `pyproject.toml`、ディレクトリ作成、`config.toml` のサンプル、`server/main.py` の空アプリ起動確認。
2. **CameraWorker のみ動かす**: スクリプトで `get_latest()` した画像を画面に保存できるところまで確認。
3. **MJPEG プレビュー**: `/preview.mjpg` を実装し、ブラウザで `<img>` 表示確認。
4. **静的UI（プレビューだけ）**: `index.html` で映像が見えるところまで。
5. **ROI 設定UI**: Canvas での矩形描画と `POST /api/config` 連携。
6. **Analyzer 単体動作**: PNG2枚を手動で `references/` に置き、コマンドラインから類似度計算が走ることを確認。
7. **基準画像登録API**: 「現フレームから登録」「ファイルから登録」両モードを実装。
8. **AnalysisLoop と RingBuffer**: 結果がメモリに溜まり、`GET /api/history` で取れることを確認。
9. **WebSocket配信**: `/ws/metrics` を接続して、最初の解析結果が流れることを確認。
10. **チャート表示**: uPlot に履歴 + WS差分を流して、リアルタイム時系列が動くことを確認。
11. **キャリブレーションUI**: 状態ごとの閾値・温度スライダーを実装し、サーバー側に反映。

各ステップで「終了条件」を明確にしておけば、PoCとして手戻りが少なく完成まで到達できる。

---

## 11. 動作確認シナリオ

1. Tapo C232 が同一LANで稼働している。
2. Tapoアプリでカメラアカウントを作成（ユーザー名・パスワード）。
3. `config.toml` の `[camera].url` に RTSP URL を設定。
4. `uvicorn server.main:app --host 0.0.0.0 --port 8000` で起動。
5. ブラウザで `http://<サーバーのLAN IP>:8000/` を開く。
6. 映像が表示されることを確認。
7. ROIをドラッグで指定。
8. 「現フレームから登録」で、想定する状態を2〜3個登録（例: `door_closed`, `door_open`）。
9. 状態を切り替える操作を実カメラ前で行い、チャート上の `p_i` と `p_none` が期待通り変化することを確認。
10. 必要に応じて状態ごとの閾値・温度をスライダーで調整。

---

## 12. 本PoCで意図的に実装しないこと

将来的な拡張余地として、以下は本PoCの範囲外とする：

- 認証・認可
- 複数カメラの同時運用
- 複数ROIの同時運用
- 解析結果の長期永続化
- アナライザの差し替えUI（コードレベルでは差し替え可能だが、実行時切替UIは作らない）
- WebRTCによる低遅延プレビュー（MJPEGで代替）
- アラート通知
- 複数アナライザのシャドー実行・比較

これらは本PoCの動作と評価が済んでから、必要性に応じて段階的に追加する。

---

## 付録A. 設定値の既定一覧

| キー | 既定値 | 用途 |
|---|---|---|
| `camera.reconnect_max_delay` | 30.0 | RTSP再接続の最大遅延秒 |
| `analysis.rate_hz` | 3.0 | 解析実行レート |
| `history.seconds` | 3600 | オンメモリ履歴の保持秒数 |
| `preview.fps` | 10 | MJPEGの上限fps |
| `states.<name>.threshold` | 0.85 | sigmoidキャリブレーションの閾値 |
| `states.<name>.temperature` | 0.05 | sigmoidキャリブレーションの温度 |
| `server.host` | "0.0.0.0" | バインドアドレス |
| `server.port` | 8000 | バインドポート |

## 付録B. キャリブレーションのチューニング指針

- 「同じ状態のはずなのに `p_i` が低めに出る」 → `θ_i` を下げる（例: 0.85 → 0.78）。
- 「違う状態にも `p_i` が高く出る」 → `θ_i` を上げる、または `τ_i` を小さくする（境界を急峻に）。
- 「ノイズで揺れすぎる」 → `analysis.rate_hz` を下げる、もしくはクライアント側で移動平均を取る。
- 「`p_none` が常に高すぎる」 → 全状態の `θ_i` を下げる方向で調整。
- 「`p_none` が常に0に貼り付く」 → 全状態の `θ_i` を上げる方向で調整。

