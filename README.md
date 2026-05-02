# Realtime Vision Server

RTSP カメラ映像を取り込み、ROI を MobileNetV3-Small で解析し、状態確率を REST / WebSocket / MJPEG と単一ページ UI で提供する PoC です。

## 要件

- Python 3.11 以上
- `uv`
- 同一 LAN 上で到達可能な RTSP カメラ

このワークスペースの既定 `python3` は 3.10 系なので、実行時は `uv` で 3.11 以上を使ってください。

## セットアップ

```bash
uv python install 3.11
uv venv --python 3.11
uv sync
```

## 起動

ルートの `config.toml` には `active_camera_id`、`camera_ids`、履歴長、プレビュー FPS、HTTP サーバー設定などの全体設定を保存します。

各 RTSP サーバー固有の設定と基準画像は `camera_data/<camera_id>/` に保存されます。

- `camera_data/<camera_id>/config.toml`
  - `analysis.rate_hz`
  - `analysis.rois.*`
  - `states.*`
- `camera_data/<camera_id>/*.png`
  - 基準画像

起動:

```bash
uv run uvicorn server.main:app --host 0.0.0.0 --port 8000
```

ブラウザで `http://127.0.0.1:8000/` を開くと、RTSP サーバー選択、プレビュー、ROI 編集、基準画像管理、時系列チャートを利用できます。

基準画像はフレーム全体を保存し、解析時に現在の ROI を基準画像側へスケーリングして切り出して比較します。既存の ROI 切り出し基準画像を使っている場合は、再登録した方が整合が取れます。

複数の RTSP サーバーを登録でき、アクティブな 1 台だけを解析対象にします。ROI と状態定義、基準画像は RTSP サーバーごとに `camera_data/<camera_id>/` へ分離され、切り替え時に時系列履歴はクリアされます。

## 主な API

- `GET /api/config`
- `POST /api/config`
- `GET /api/references`
- `POST /api/references/{state_name}?mode=upload|current`
- `DELETE /api/references/{state_name}`
- `GET /api/references/{state_name}/image`
- `GET /api/history`
- `GET /preview.mjpg`
- `WS /ws/metrics`

## Box Counting App

同じレポジトリ内に、テンプレートマッチングで箱数を数える別アプリを追加しています。

- 設定: `box_counting_server/app.toml`
- カメラ別データ: `box_counting_server/camera_data/<camera_id>/`
- 起動:

```bash
uv run uvicorn box_counting_server.server.main:app --host 0.0.0.0 --port 8001
```
