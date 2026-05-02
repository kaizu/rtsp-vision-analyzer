# 箱カウント・リアルタイム解析サーバー — 差分仕様書

本書は、既存の「リアルタイム映像解析サーバー仕様書」(以下 **基準仕様書**)からの **差分のみ** を記述する。

基準仕様書: `realtime-vision-server-spec.md`

---

## 1. 本PoCの目的

RTSPカメラから流れる映像をリアルタイムに解析し、**指定した範囲(ROI)内に存在する直方体の箱の個数を時系列ストリームとして配信する** サーバーを構築する。

- 解析手法: テンプレートマッチング(マルチスケール対応、回転非対応)
- テンプレート: 1枚固定(将来拡張余地あり)
- 結果: `count`(整数) + 検出枠座標(ライブオーバーレイ用)

---

## 2. 基準仕様書から流用する部分

以下は基準仕様書の記述をそのまま流用する。本書では再記述しない。

| 章 | 内容 | 流用方針 |
|---|---|---|
| 2章 全体構成 | プロセス構成、データフロー | **そのまま流用**(MobileNet部分のみテンプレートマッチングに置換) |
| 3.1 RTSP取り込み | プロトコル、URL形式、再接続戦略、最新フレーム保持 | **そのまま流用** |
| 3.3 ROI | 矩形1個、座標系、境界クリップ | **そのまま流用** |
| 3.5 時系列保持・配信 | RingBuffer、保持期間、WebSocket配信、`GET /api/history` | **そのまま流用**(中身のJSONスキーマのみ置換、後述) |
| 3.6 映像プレビュー | MJPEG over HTTP、`/preview.mjpg`、ROIエディタ | **そのまま流用** |
| 6章 プロジェクト構成 | ディレクトリ構成 | **構成変更あり**(後述) |
| 7章 依存ライブラリ | FastAPI/uvicorn/OpenCV/numpy/pillow/pydantic/python-multipart | **そのまま流用**。`torch`, `torchvision` は **不要** なので削除 |
| 8.2 `camera.py` (CameraWorker) | 実装コード | **そのまま流用** |
| 8.4 `ring.py` | 実装コード | **そのまま流用** |
| 8.6 `routes_preview.py` | 実装コード | **そのまま流用** |
| 9章 フロントエンド画面レイアウト | ライブ映像 + ROIエディタ、時系列チャート | **流用**(状態管理パネル → テンプレート登録パネルに置換) |
| 11章 動作確認シナリオ | 起動手順、ブラウザでの確認手順 | **流用**(状態登録 → テンプレート登録に置換) |

---

## 3. 変更点

### 3.1 解析手法の置換: MobileNet → テンプレートマッチング

基準仕様書 3.2節 全体を以下に置換する。

#### 3.1.1 採用手法

**OpenCV `cv2.matchTemplate` を用いたマルチスケール・テンプレートマッチング**を使用する。

選定理由:
- 学習不要、依存はOpenCVのみ
- 「同じ物体を画像内で複数検出してカウントする」というタスクに直接適合
- CPU上で高速に動作(1Hz実行に十分)
- 実装コードが短く、PoCに適する

#### 3.1.2 アルゴリズム

1. **テンプレート前処理(登録時に1回実行、以後キャッシュ)**:
   - PNG/JPEGを読み込み、グレースケール化
   - 設定された各倍率(`scales`)でリサイズしたテンプレートを事前生成し、メモリにキャッシュする
2. **各解析tick(既定1Hz)**:
   - 最新フレームを取得し、ROIで切り出し、グレースケール化
   - 各スケールのテンプレートに対して `cv2.matchTemplate(roi_gray, T_s, cv2.TM_CCOEFF_NORMED)` を実行
   - 各スケールでスコア閾値 `match_threshold` 以上の全座標を検出候補として抽出
   - 全スケールの検出候補を統合(座標、サイズ、スコアの配列)
3. **NMS(非最大値抑制)**:
   - IoU閾値 `nms_iou_threshold` で重複検出を除去
   - 同じ箱が複数スケールで二重検出されるのを防ぐ
4. **座標変換**:
   - ROI相対座標を **フレーム絶対座標** に変換 `(x + ROI.x, y + ROI.y, w, h)`
5. **配信**:
   - `count = len(detections)`
   - WebSocketには `count` と `detections` の両方を送信
   - RingBufferには `{ts, count}` のみ保存

#### 3.1.3 既定パラメータ

| パラメータ | 既定値 | 用途 |
|---|---|---|
| `match_threshold` | `0.7` | `TM_CCOEFF_NORMED` のスコア閾値 |
| `nms_iou_threshold` | `0.3` | NMSの重なり閾値 |
| `scales` | `[0.8, 0.9, 1.0, 1.1, 1.2]` | マルチスケール用倍率 |

実運用では実画像で調整する。本PoCでは設定ファイル(`config.toml`)直接編集で対応し、**スライダーUIは省略する**。

#### 3.1.4 テンプレート未登録時の扱い

- テンプレートが未登録の場合、解析tickでは **`count=0`、`detections=[]`** を毎tick配信する
- フロントエンドは別途「テンプレート未登録」のバナーを表示し、グラフ上のゼロ値が「箱なし」なのか「未登録」なのかをユーザに区別させる

### 3.2 状態多管理の廃止: 単一テンプレート1枚に簡素化

基準仕様書 3.4節(基準画像の管理)を以下に置換する。

- **テンプレートはカメラごとに1枚** (`template.png`)
- 登録方法は2種類(基準仕様書と同じ):
  1. ファイルアップロード(PNG/JPEG)
  2. 現フレームから矩形指定で切り出し登録(後述の「テンプレート選択UI」参照)
- 削除も可能
- 登録/更新時にスケール済みキャッシュを再構築

### 3.3 ファイル配置: カメラごとのディレクトリ管理

基準仕様書 4章および6章のファイル配置を以下に置換する。

```
box-counting-server/
├── pyproject.toml
├── app.toml                       # ★新規: サーバー全体の設定
├── camera_data/                   # ★新規: カメラ別データ
│   └── camera_1/
│       ├── config.toml            # このカメラ固有の設定
│       └── template.png           # このカメラのテンプレート画像(任意)
├── server/
│   ├── __init__.py
│   ├── main.py
│   ├── app_config.py              # ★新規: app.toml 読み込み
│   ├── camera_config.py           # 旧 config.py、各カメラのconfig.toml読み書き
│   ├── camera.py                  # 流用(基準仕様書 8.2)
│   ├── analyzer.py                # ★中身置換: テンプレートマッチング実装
│   ├── ring.py                    # 流用(基準仕様書 8.4)
│   ├── pipeline.py                # 流用ベース(中身は新analyzer向けに調整)
│   ├── routes_api.py              # API URLにカメラID追加
│   ├── routes_ws.py               # WS URLにカメラID追加
│   ├── routes_preview.py          # 流用(URLにカメラID追加)
│   └── static/
│       ├── index.html
│       ├── app.js
│       └── style.css
└── README.md
```

### 3.4 設定ファイルの2層化

#### 3.4.1 `app.toml` (新規・サーバー全体設定)

```toml
[server]
host = "0.0.0.0"
port = 8000

[cameras]
# 起動時に有効化するカメラID一覧
# camera_data/<id>/ ディレクトリが存在する必要がある
enabled = ["camera_1"]
```

#### 3.4.2 `camera_data/<camera_id>/config.toml` (カメラごとの設定)

基準仕様書 4.1節の `config.toml` から以下を変更:

- `[server]` セクション削除(app.tomlに移動)
- `[states.*]` セクション削除(状態多管理を廃止)
- `[analysis]` に検出パラメータを追加

```toml
[camera]
url = "rtsp://tapo_user:tapo_pass@192.168.1.50:554/stream2"
reconnect_max_delay = 30.0

[analysis]
# 解析実行レート (Hz)。箱は静的なので低めで十分
rate_hz = 1.0
# ROI (検索範囲)。フレームピクセル座標
roi = { x = 0, y = 0, width = 320, height = 240 }
# テンプレートマッチングの閾値
match_threshold = 0.7
# NMSの重なり閾値
nms_iou_threshold = 0.3
# マルチスケール用倍率
scales = [0.8, 0.9, 1.0, 1.1, 1.2]

[history]
seconds = 3600

[preview]
fps = 10
```

### 3.5 API URLの変更: カメラID対応

基準仕様書 5章の全エンドポイントURLを以下のように変更する。

| 用途 | 旧URL(基準仕様書) | 新URL |
|---|---|---|
| 設定取得 | `GET /api/config` | `GET /api/cameras/{camera_id}/config` |
| 設定更新 | `POST /api/config` | `POST /api/cameras/{camera_id}/config` |
| テンプレート登録 | `POST /api/references/{state}` | `POST /api/cameras/{camera_id}/template` |
| テンプレート削除 | `DELETE /api/references/{state}` | `DELETE /api/cameras/{camera_id}/template` |
| テンプレート画像取得 | `GET /api/references/{state}/image` | `GET /api/cameras/{camera_id}/template/image` |
| 履歴取得 | `GET /api/history` | `GET /api/cameras/{camera_id}/history` |
| プレビュー | `GET /preview.mjpg` | `GET /api/cameras/{camera_id}/preview.mjpg` |
| WebSocket | `WS /ws/metrics` | `WS /api/cameras/{camera_id}/ws/metrics` |

加えて、新規エンドポイントを追加:

- `GET /api/cameras` — 有効化されているカメラID一覧を返す
  ```json
  { "cameras": ["camera_1"] }
  ```

#### 3.5.1 テンプレート登録APIの仕様

```
POST /api/cameras/{camera_id}/template
```

`mode` クエリパラメータで2モードを切り替える(基準仕様書と同様の流儀):

- `mode=upload`: マルチパートでPNG/JPEGファイルを送る。サーバー側でPNGに変換して保存
- `mode=current`: 現在のフレームから、リクエストボディで指定された矩形を切り出して保存
  ```json
  {
    "x": 120, "y": 80, "width": 60, "height": 80
  }
  ```

> **注**: `mode=current` の矩形はROIとは独立した「テンプレート選択範囲」である。ROI(検索範囲)とは別概念であり、UIも別の操作として提供する。

### 3.6 WebSocketメッセージスキーマの変更

基準仕様書 5.2節を以下に置換する。

```json
{
  "ts": 1730000000.123,
  "count": 12,
  "detections": [
    { "x": 120, "y": 80, "w": 60, "h": 80, "score": 0.87 },
    { "x": 200, "y": 80, "w": 60, "h": 80, "score": 0.83 }
  ]
}
```

- `x, y, w, h`: **フレーム絶対座標** (整数ピクセル)
- `score`: マッチングスコア(`TM_CCOEFF_NORMED` の値、`[-1, 1]`)
- `detections` はライブオーバーレイ専用。**RingBufferには保存しない**

### 3.7 履歴JSONスキーマの変更

基準仕様書 3.5節の格納要素を以下に置換する。

```json
{
  "ts": 1730000000.123,
  "count": 12
}
```

`GET /api/cameras/{camera_id}/history` のレスポンス:

```json
{
  "items": [
    { "ts": 1730000000.0, "count": 11 },
    { "ts": 1730000001.0, "count": 12 }
  ]
}
```

検出枠は履歴に含めない(再接続時の `GET /history` ではオーバーレイは復元されず、次のWebSocket受信から復元される)。

---

## 4. 新規追加要素

### 4.1 検出オーバーレイ(フロントエンド)

基準仕様書 9章のフロントエンドに以下を追加する。

- ライブ映像の `<img>` の上に **2枚目のCanvas** を絶対配置で重ねる
  - 1枚目Canvas: ROIエディタ用(基準仕様書と同じ)
  - 2枚目Canvas: 検出枠オーバーレイ用(新規)
- WebSocketで `detections` を受信するたびに、2枚目Canvasをクリアし、各 `(x, y, w, h)` を矩形描画
- 矩形の色は半透明の緑(`rgba(0, 255, 0, 0.6)`)、太さ2px程度
- スコアは矩形の左上に小さく数値表示(任意、PoCでは省略可)

オーバーレイ更新は1Hz(解析レート)で、MJPEG映像(10fps)とは独立して動作する。箱は静的なため視覚的な違和感はない。

### 4.2 テンプレート選択UI

ROI(検索範囲)とは別の操作として、テンプレート画像を切り出す矩形選択UIを提供する。

- ボタン「テンプレートを選択」を押すと、ROIエディタとは別モードに入る
- マウスドラッグで矩形を描画(箱1つ分の領域)
- 確定ボタンを押すと `POST /api/cameras/{camera_id}/template?mode=current` に座標を送信
- 既存のテンプレートがある場合は確認ダイアログ後に上書き

### 4.3 テンプレート未登録バナー

`GET /api/cameras/{camera_id}/template/image` が404を返す場合、画面上部に黄色のバナーを表示:

> 「テンプレート未登録です。下の『テンプレートを選択』ボタンから箱1つ分の領域を指定してください。」

### 4.4 カメラ切替の準備(将来拡張用、PoCでは未実装)

URL構造には `{camera_id}` が含まれているが、PoCのフロントエンドは `camera_1` をハードコードする。将来複数カメラ対応時に画面上部のドロップダウンで切り替えられるよう、API側は対応済みの状態にする。

---

## 5. 主要モジュールの実装方針(変更分のみ)

### 5.1 `server/analyzer.py` (中身を完全置換)

```python
import cv2
import numpy as np
from pathlib import Path

class Analyzer:
    def __init__(self, scales: list[float]):
        self.scales = scales
        # スケール済みテンプレートのキャッシュ: list[np.ndarray]
        self._scaled_templates: list[np.ndarray] = []
        self._template_size: tuple[int, int] | None = None  # (w, h) at scale 1.0

    def load_template(self, path: Path) -> bool:
        """テンプレート画像を読み込み、スケール済みキャッシュを構築する。"""
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return False
        self._build_cache(img)
        return True

    def set_template_from_array(self, img_bgr: np.ndarray) -> None:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        self._build_cache(gray)

    def clear_template(self) -> None:
        self._scaled_templates = []
        self._template_size = None

    def has_template(self) -> bool:
        return len(self._scaled_templates) > 0

    def _build_cache(self, gray: np.ndarray) -> None:
        h, w = gray.shape
        self._template_size = (w, h)
        self._scaled_templates = []
        for s in self.scales:
            new_w, new_h = max(1, int(w * s)), max(1, int(h * s))
            scaled = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_AREA)
            self._scaled_templates.append(scaled)

    def detect(self, roi_bgr: np.ndarray,
               match_threshold: float,
               nms_iou_threshold: float) -> list[dict]:
        """ROI画像から箱を検出する。座標はROI相対。"""
        if not self.has_template():
            return []
        roi_gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        candidates: list[tuple[int, int, int, int, float]] = []  # (x, y, w, h, score)

        for tmpl in self._scaled_templates:
            th, tw = tmpl.shape
            if roi_gray.shape[0] < th or roi_gray.shape[1] < tw:
                continue
            res = cv2.matchTemplate(roi_gray, tmpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= match_threshold)
            for x, y in zip(xs, ys):
                candidates.append((int(x), int(y), tw, th, float(res[y, x])))

        return _nms(candidates, nms_iou_threshold)


def _nms(candidates: list[tuple[int, int, int, int, float]],
         iou_threshold: float) -> list[dict]:
    """スコア降順にソートし、IoUが閾値を超えるものを除去。"""
    if not candidates:
        return []
    # スコア降順
    sorted_cands = sorted(candidates, key=lambda c: c[4], reverse=True)
    kept: list[tuple[int, int, int, int, float]] = []
    for cand in sorted_cands:
        if all(_iou(cand, k) < iou_threshold for k in kept):
            kept.append(cand)
    return [{"x": x, "y": y, "w": w, "h": h, "score": s} for x, y, w, h, s in kept]


def _iou(a, b) -> float:
    ax1, ay1, aw, ah, _ = a
    bx1, by1, bw, bh, _ = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0
```

### 5.2 `server/pipeline.py` (調整)

基準仕様書 8.5節の `AnalysisLoop` を以下のように調整する(キャリブレーション処理を削除し、検出処理に置換)。

```python
import asyncio, time

class AnalysisLoop:
    def __init__(self, camera_id, camera, analyzer, ring, broadcaster, config_provider):
        self.camera_id = camera_id
        self.camera = camera
        self.analyzer = analyzer
        self.ring = ring
        self.broadcaster = broadcaster
        self.cfg = config_provider

    async def run(self):
        while True:
            cfg = self.cfg()
            interval = 1.0 / max(cfg.analysis.rate_hz, 0.1)
            await asyncio.sleep(interval)

            frame = self.camera.get_latest()
            if frame is None:
                continue
            roi = self._crop(frame, cfg.analysis.roi)
            if roi is None:
                # ROI不正でも count=0 を配信
                detections = []
            else:
                detections = self.analyzer.detect(
                    roi,
                    cfg.analysis.match_threshold,
                    cfg.analysis.nms_iou_threshold,
                )
                # ROI相対 → フレーム絶対座標へ変換
                for d in detections:
                    d["x"] += cfg.analysis.roi.x
                    d["y"] += cfg.analysis.roi.y

            ts = time.time()
            count = len(detections)

            # 履歴(オンメモリ)には count のみ保存
            self.ring.append({"ts": ts, "count": count})

            # WebSocketには検出枠も配信
            await self.broadcaster({
                "ts": ts,
                "count": count,
                "detections": detections,
            })

    @staticmethod
    def _crop(frame, roi):
        # 基準仕様書 8.5 と同一
        ...
```

### 5.3 `server/main.py` (調整)

基準仕様書 8.7節の起動シーケンスに以下を追加する:

1. `app.toml` を読み込み、有効カメラID一覧を取得
2. 各カメラID に対して以下を実行:
   - `camera_data/<id>/config.toml` を読み込み
   - `CameraWorker` を起動
   - `Analyzer` を初期化、`camera_data/<id>/template.png` があればロード
   - `Ring` と `Broadcaster` を初期化(カメラごとに独立)
   - `AnalysisLoop` を `asyncio.create_task` で起動
3. 全カメラ分の `Worker` / `Analyzer` / `Ring` / `Broadcaster` をAppStateに登録
4. ルータでは `{camera_id}` パスパラメータから対応するインスタンスを取得

---

## 6. 実装手順(基準仕様書 10章を改訂)

1. **足場作り**: ディレクトリ作成、`app.toml`/`camera_data/camera_1/config.toml` のサンプル、空アプリ起動
2. **CameraWorker のみ動かす**(基準仕様書と同じ)
3. **MJPEG プレビュー**(基準仕様書と同じ、URLに `camera_id` を含む)
4. **静的UI(プレビューだけ)**: ハードコードされた `camera_1` のMJPEG表示
5. **ROI 設定UI**: Canvas での矩形描画と `POST /api/cameras/camera_1/config`
6. **Analyzer 単体動作**: `camera_data/camera_1/template.png` を手動配置し、コマンドライン or 単体スクリプトでテンプレートマッチングが動くことを確認
7. **テンプレート登録API**: `mode=upload` と `mode=current` を実装
8. **テンプレート選択UI**: ROIエディタとは別モードの矩形選択を実装
9. **AnalysisLoop と RingBuffer**: 結果(count)がメモリに溜まり、`GET /api/cameras/camera_1/history` で取れることを確認
10. **WebSocket配信**: `/api/cameras/camera_1/ws/metrics` で `{ts, count, detections}` が流れることを確認
11. **チャート表示**: uPlotで count の時系列を表示
12. **検出オーバーレイ**: 2枚目Canvasに `detections` を描画

---

## 7. 動作確認シナリオ(基準仕様書 11章を改訂)

1. Tapo C232 が同一LANで稼働している
2. Tapoアプリでカメラアカウントを作成
3. `camera_data/camera_1/config.toml` の `[camera].url` にRTSP URLを設定
4. `app.toml` の `[cameras].enabled = ["camera_1"]` を確認
5. `uvicorn server.main:app --host 0.0.0.0 --port 8000` で起動
6. ブラウザで `http://<サーバーのLAN IP>:8000/` を開く
7. 映像が表示され、「テンプレート未登録」バナーが見えることを確認
8. 「テンプレートを選択」ボタンを押し、フレーム上で**箱1つ分**を矩形ドラッグして登録
9. ROI(検索範囲)を矩形ドラッグで指定
10. しばらく待ち、検出された箱に緑の枠が重畳表示されること、チャート上に `count` が記録されていくことを確認
11. `match_threshold` や `scales` を `config.toml` で調整し、再起動して結果を比較

---

## 8. PoC範囲外(基準仕様書 12章に追記)

基準仕様書 12章の項目に加えて:

- 複数テンプレート登録(現状1枚固定)
- 回転対応(現状非対応)
- 検出パラメータのスライダーUI(現状TOML編集のみ)
- フロントエンドのカメラ切替ドロップダウン(URL設計は対応済み、UI未実装)
- 検出枠スコアの数値表示(必要なら容易に追加可能)

---

## 付録A. 設定値の既定一覧(本PoC固有のもの)

| キー | 既定値 | 用途 |
|---|---|---|
| `analysis.rate_hz` | `1.0` | 解析実行レート(箱は静的なので低め) |
| `analysis.match_threshold` | `0.7` | テンプレートマッチング相関閾値 |
| `analysis.nms_iou_threshold` | `0.3` | NMS重なり閾値 |
| `analysis.scales` | `[0.8, 0.9, 1.0, 1.1, 1.2]` | マルチスケール倍率 |

その他の値は基準仕様書 付録A を参照。

## 付録B. パラメータチューニング指針

- 「同じ箱が複数回カウントされる」 → `nms_iou_threshold` を下げる(例 0.3 → 0.2)、または `scales` の刻みを粗くする
- 「箱を見落とす」 → `match_threshold` を下げる(例 0.7 → 0.6)
- 「箱でないものをカウントする」 → `match_threshold` を上げる、テンプレートをよりクリアな1個に取り直す
- 「奥の小さい箱を取りこぼす」 → `scales` の下限を下げる(例 0.8 → 0.6)
- 「処理が重い」 → `scales` の数を減らす、`rate_hz` を下げる、ROIを必要最小限に絞る
