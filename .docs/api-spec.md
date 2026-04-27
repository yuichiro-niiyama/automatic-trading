# API仕様

ベースURL: `domain/api/**`

Swagger UI: `domain/api/docs`
OpenAPI JSON: `domain/api/openapi.json`

## Health

GET /api/health

## Bot制御

POST /api/bot/start
POST /api/bot/stop
GET /api/bot/status

## 注文

POST /api/orders/market
POST /api/orders/limit
DELETE /api/orders/{order_id}
GET /api/orders

## ポジション

GET /api/positions
POST /api/positions/close-all

## 損益

GET /api/pnl/today
GET /api/pnl/history

## 設定

GET /api/settings
PATCH /api/settings
