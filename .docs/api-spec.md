# API仕様

ベースURL: `/api/**`

Swagger UI: `/api/docs`
OpenAPI JSON: `/api/openapi.json`

## Health

GET /api/health

## Broker / moomoo

GET /api/broker/status

- OpenD の待受ホスト、ポートへ接続できるかを確認する。
- デフォルトは `127.0.0.1:11111`。
- この API は口座情報取得や注文送信を行わない。

GET /api/broker/connection

- moomoo Python SDK 経由で OpenD に接続し、`get_global_state()` を確認する。
- `qot_logined`、`trd_logined`、OpenD バージョン、プログラム状態を返す。
- この API は注文送信を行わない。
- 失敗時メッセージは `timeout while waiting for OpenD response` / `OpenD connection was closed or refused` など原因分類つきで返す。

GET /api/broker/account

- 口座一覧、取引権限、資金情報を取得する。
- `get_acc_list()` と `accinfo_query()` を利用する。
- 読み取り専用で、取引パスワードの unlock や注文送信は行わない。

GET /api/broker/permissions

- 口座一覧から取引市場権限と口座種別を要約して取得する。
- `get_acc_list()` を利用する。
- 読み取り専用で、注文送信は行わない。

GET /api/broker/capabilities

- 取引権限、設定市場の利用可否、許可済み注文種別の利用可否を一括確認する。
- `get_acc_list()` と `acctradinginfo_query()` を利用する。
- 主なクエリは `symbol`, `price`。
- 運用前の最終チェック用途（Phase2 完了判定）として利用する。

GET /api/broker/trading-info

- 指定銘柄、注文種別、価格に対する取引可能数量を取得する。
- `acctradinginfo_query()` を利用する。
- 主なクエリは `symbol`, `order_type`, `price`。

GET /api/broker/order-types

- 指定銘柄、価格で注文種別ごとの利用可否を確認する。
- `acctradinginfo_query()` を注文種別ごとに実行する。
- 主なクエリは `symbol`, `price`, `order_types`。
- `order_types` 未指定時は `MOOMOO_ALLOWED_ORDER_TYPES` の設定値を利用する。
- `MOOMOO_ALLOWED_ORDER_TYPES_PAPER` / `MOOMOO_ALLOWED_ORDER_TYPES_LIVE` が設定されている場合はそちらを優先する。

GET /api/broker/positions

- 現在の保有ポジション一覧を取得する。
- `position_list_query()` を利用する。
- 読み取り専用で、注文送信やポジション変更は行わない。

GET /api/broker/orders

- 当日注文または履歴注文を取得する。
- `history=false` の場合は `order_list_query()`、`history=true` の場合は `history_order_list_query()` を利用する。
- 読み取り専用で、注文作成、変更、キャンセルは行わない。

GET /api/broker/executions

- 当日約定または履歴約定を取得する。
- `history=false` の場合は `deal_list_query()`、`history=true` の場合は `history_deal_list_query()` を利用する。
- 読み取り専用で、注文送信やポジション変更は行わない。

## Market Data

GET /api/market/symbols
POST /api/market/symbols
DELETE /api/market/symbols/{symbol}
GET /api/market/quotes
GET /api/market/snapshots
GET /api/market/candles

- 指定銘柄のローソク足を取得する。
- `request_history_kline()` を利用する。
- 主なクエリは `symbol`, `ktype`, `count`。

## Bot制御

POST /api/bot/start
POST /api/bot/stop
POST /api/bot/emergency-stop
GET /api/bot/status
PATCH /api/bot/mode

## 注文

POST /api/orders/market
POST /api/orders/limit
DELETE /api/orders/{order_id}
GET /api/orders

## ポジション

GET /api/positions
POST /api/positions/close-all

## 戦略

GET /api/strategies
GET /api/strategies/{strategy_id}
PATCH /api/strategies/{strategy_id}
GET /api/signals

## 損益

GET /api/pnl/today
GET /api/pnl/history

## 設定

GET /api/settings
PATCH /api/settings
GET /api/risk-settings
PATCH /api/risk-settings

## 通知・監査

GET /api/notifications/test
GET /api/audit-logs
