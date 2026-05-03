# 実売買運用手順

## 1. 起動前チェックリスト

紙取引から実売買への移行前に以下を確認する。

- [ ] OpenD が起動しており、接続可能である（`GET /api/broker/status`）
- [ ] 口座情報が取得できる（`GET /api/broker/account`）
- [ ] 取引権限・注文種別が確認済み（`GET /api/broker/capabilities`）
- [ ] BotSetting のリスク上限（max_daily_loss, stop_loss_pct, take_profit_pct）が設定済み
- [ ] 緊急停止が解除されている（`GET /api/bot/status` で emergency_stop_active=false）
- [ ] 十分な資金余力がある
- [ ] 監視銘柄リストが正しく設定されている
- [ ] 戦略パラメータが意図した値になっている

## 2. モード切替手順

### paper → live への切替

```
PATCH /api/bot/mode
{
  "trading_mode": "live",
  "confirmed": true
}
```

- `confirmed: false` でリクエストすると確認待ちレスポンスが返る。
- 緊急停止中は live への切替がブロックされる。
- 切替後、すべての注文は `confirmed: true` 必須となる。

### live → paper への切替（ロールバック）

```
PATCH /api/bot/mode
{
  "trading_mode": "paper"
}
```

- live → paper は即時切り替わり、確認不要。
- 異常検知時は速やかに paper へ戻す。

## 3. 発注フロー（live モード時）

live モードでの発注は二段階確認が必要。

1. **確認リクエスト**（`confirmed: false`）
   ```
   POST /api/paper/orders
   {
     "symbol": "US.AAPL",
     "side": "BUY",
     "order_type": "MARKET",
     "qty": 10,
     "confirmed": false
   }
   ```
   レスポンス: `status: "CONFIRMATION_REQUIRED"`, `confirmation_required: true`

2. **確定リクエスト**（`confirmed: true`）
   ```
   POST /api/paper/orders
   {
     "symbol": "US.AAPL",
     "side": "BUY",
     "order_type": "MARKET",
     "qty": 10,
     "confirmed": true
   }
   ```
   レスポンス: 実際の発注結果（`FILLED` / `PENDING` / `REJECTED`）

## 4. 緊急時ロールバック手順

### 緊急停止の発動

```
POST /api/paper/emergency-stop?reason=market_crash&activate=true
```

- 全ポジションが成行決済される。
- 以降の新規注文はブロックされる。
- live モードも実質的に停止される（paper への切替は可能）。

### 緊急停止の解除

```
POST /api/paper/emergency-stop?activate=false
```

### 全ポジション手動決済

```
POST /api/positions/close-all
```

## 5. 監視項目

- Bot 状態: `GET /api/bot/status` で trading_mode, daily_realized_pl, emergency_stop を定期確認
- 注文一覧: `GET /api/paper/orders` で未決済・約定状況を確認
- ポジション: `GET /api/paper/positions` で保有状況と含み損益を確認
- 損切・利確: `POST /api/paper/check-risk` で閾値判定を手動実行可能

## 6. トラブルシューティング

| 症状 | 確認項目 | 対処 |
|------|----------|------|
| 注文が通らない | Bot 状態、緊急停止 | GET /api/bot/status |
| 二重発注の疑い | 注文一覧 | GET /api/paper/orders |
| 想定外のポジション | ポジション一覧 | GET /api/paper/positions |
| OpenD 切断 | Broker 状態 | GET /api/broker/status |
| 損失拡大 | 日次損益 | GET /api/bot/status → 緊急停止 |
