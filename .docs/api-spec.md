# API仕様

ベースURL: `domain/api/**`

Swagger UI: `domain/api/docs`
OpenAPI JSON: `domain/api/openapi.json`

## Health

GET /api/health

## Broker / moomoo

GET /api/broker/status
GET /api/broker/account
GET /api/broker/permissions
GET /api/broker/positions
GET /api/broker/orders
GET /api/broker/executions

## Market Data

GET /api/market/symbols
POST /api/market/symbols
DELETE /api/market/symbols/{symbol}
GET /api/market/quotes
GET /api/market/candles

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
