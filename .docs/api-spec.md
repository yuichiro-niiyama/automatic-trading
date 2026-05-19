# API仕様

ベースURL: `/api/**`

Swagger UI: `/api/docs`
OpenAPI JSON: `/api/openapi.json`

## Health

GET /api/health

## Broker / moomoo

**環境選択**: `/api/broker/status` と `/api/broker/connection` を除く全 Broker API は `system_setting.trading_mode` に従って paper（SIMULATE）または live（REAL）環境に接続する。`trading_mode` パラメータは env var より優先される。

**注文セッション**: 注文セッションは `trading_mode` と口座能力に応じて決定される。live は既定で `Session.ALL`、paper は既定でセッション未指定（RTH相当）。US margin paper 口座（`sim_acc_type=STOCK_AND_OPTION`）かつ ETH 条件時のみ `session=ETH` を利用する。

GET /api/broker/status

- OpenD の待受ホスト、ポートへ接続できるかを確認する。
- デフォルトは `127.0.0.1:11111`。
- この API は口座情報取得や注文送信を行わない。
- `trading_mode` 非依存。

GET /api/broker/connection

- moomoo Python SDK 経由で OpenD に接続し、`get_global_state()` を確認する。
- `qot_logined`、`trd_logined`、OpenD バージョン、プログラム状態を返す。
- この API は注文送信を行わない。
- 失敗時メッセージは `timeout while waiting for OpenD response` / `OpenD connection was closed or refused` など原因分類つきで返す。
- `trading_mode` 非依存。

GET /api/broker/account

- 口座一覧、取引権限、資金情報を取得する。
- `get_acc_list()` と `accinfo_query()` を利用する。
- 読み取り専用で、取引パスワードの unlock や注文送信は行わない。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/permissions

- 口座一覧から取引市場権限と口座種別を要約して取得する。
- `get_acc_list()` を利用する。
- 読み取り専用で、注文送信は行わない。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/capabilities

- 取引権限、設定市場の利用可否、許可済み注文種別の利用可否を一括確認する。
- `get_acc_list()` と `acctradinginfo_query()` を利用する。
- 主なクエリは `symbol`, `price`。
- 運用前の最終チェック用途（Phase2 完了判定）として利用する。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/trading-info

- 指定銘柄、注文種別、価格に対する取引可能数量を取得する。
- `acctradinginfo_query()` を利用する。
- 主なクエリは `symbol`, `order_type`, `price`。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/order-types

- 指定銘柄、価格で注文種別ごとの利用可否を確認する。
- `acctradinginfo_query()` を注文種別ごとに実行する。
- 主なクエリは `symbol`, `price`, `order_types`。
- `order_types` 未指定時は `MOOMOO_ALLOWED_ORDER_TYPES` の設定値を利用する。
- `MOOMOO_ALLOWED_ORDER_TYPES_PAPER` / `MOOMOO_ALLOWED_ORDER_TYPES_LIVE` が設定されている場合はそちらを優先する。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/positions

- 現在の保有ポジション一覧を取得する。
- `position_list_query()` を利用する。
- 読み取り専用で、注文送信やポジション変更は行わない。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/orders

- 当日注文または履歴注文を取得する。
- `history=false` の場合は `order_list_query()`、`history=true` の場合は `history_order_list_query()` を利用する。
- 読み取り専用で、注文作成、変更、キャンセルは行わない。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

GET /api/broker/executions

- 当日約定または履歴約定を取得する。
- `history=false` の場合は `deal_list_query()`、`history=true` の場合は `history_deal_list_query()` を利用する。
- 読み取り専用で、注文送信やポジション変更は行わない。
- `system_setting.trading_mode` に従って paper/live 環境を自動選択する。

## Market Data

GET /api/market/snapshots

- 指定銘柄のマーケットスナップショット（現在値・気配値・出来高）を取得する。
- クエリ: `symbols`（カンマ区切り複数指定可）。

GET /api/market/candles

- 指定銘柄のローソク足を取得する。
- クエリ: `symbol`, `ktype`（デフォルト K_DAY）, `count`。

## Bot制御

GET /api/bot/status

- Bot の現在状態を返す。
- レスポンス: `trading_mode`（paper/live）, `security_firm`, `market`, `currency`, `emergency_stop_active`, `emergency_stop_reason`, `daily_realized_pl`, `max_daily_loss`, `stop_loss_pct`（信用買い損切ライン%）, `take_profit_pct`（信用買い利確ライン%）, `stop_loss_pct_short`（信用売り損切ライン%）, `take_profit_pct_short`（信用売り利確ライン%）, `max_positions`（同時保有ポジション上限, 0=無制限）, `max_capital_per_symbol_pct`（1銘柄あたり資金配分上限%, 0=無制限）, `bot_enabled`, `long_enabled`（信用買い許可）, `short_enabled`（信用売り許可）, `loop_running`（取引ループがバックグラウンドで実行中か）, `auto_start_enabled`（自動開始/終了の有効状態）, `auto_start_time`（自動開始時刻 JST HH:MM形式）, `auto_end_time`（自動終了時刻 JST HH:MM形式）, `auto_close_before_end`（終了前自動決済の有効状態）, `auto_close_minutes`（終了何分前に決済するか）, `base_capital`（基準元本。損益計算の起点。入金時に更新）。

PATCH /api/bot/mode

- 取引モードを切り替える。
- Body: `trading_mode`（paper/live）, `confirmed`（paper→live 時は true 必須）。
- live→paper は即時切替、paper→live は `confirmed: true` 必須。
- 緊急停止中は paper→live 切替不可。
- レスポンス: `previous_mode`, `current_mode`, `message`, `requires_confirmation`。

POST /api/bot/start

- バックグラウンドの取引ループを開始する。
- 実行中は監視銘柄ごとにシグナル評価・注文・リスク管理が自動実行される。
- レスポンス: `ok`, `message`。

POST /api/bot/stop

- バックグラウンドの取引ループを停止する。
- レスポンス: `ok`, `message`。

PATCH /api/bot/settings

- Bot のリスク上限や自動運転フラグを更新する。指定された項目のみ部分更新。
- Body（すべて省略可）: `max_daily_loss`, `stop_loss_pct`（信用買い損切%）, `take_profit_pct`（信用買い利確%）, `stop_loss_pct_short`（信用売り損切%）, `take_profit_pct_short`（信用売り利確%）, `max_positions`, `max_capital_per_symbol_pct`, `enabled`, `long_enabled`（信用買い許可）, `short_enabled`（信用売り許可）, `auto_start_enabled`（自動開始/終了のON/OFF）, `auto_start_time`（開始時刻 JST HH:MM）, `auto_end_time`（終了時刻 JST HH:MM）, `auto_close_before_end`（終了前自動決済のON/OFF）, `auto_close_minutes`（終了何分前に決済か, デフォルト5）, `base_capital`（基準元本）。
- 信用買い・信用売り（空売り）で異なる損切・利確ラインを個別設定可能。
- 自動開始/終了がONの時、指定時刻に取引ループが自動開始・終了する。手動開始/終了は常に可能。
- 終了前自動決済がONの場合、`auto_end_time` の `auto_close_minutes` 分前に全ポジション（買い・空売りとも）が成行決済される。
- 終了前自動決済が一度実行されると、同一セッション中はシグナル由来の新規エントリー（BUY/SELL）を停止する。次回 `start` または次セッション開始で再開される。
- 23:30〜06:00のような日またぎセッションにも対応。
- レスポンス: `message`, `max_daily_loss`, `stop_loss_pct`, `take_profit_pct`, `stop_loss_pct_short`, `take_profit_pct_short`, `max_positions`, `max_capital_per_symbol_pct`, `enabled`, `long_enabled`, `short_enabled`, `auto_start_enabled`, `auto_start_time`, `auto_end_time`, `auto_close_before_end`, `auto_close_minutes`, `base_capital`。

## システム設定

GET /api/system-settings

- 現在のシステム設定を返す。
- レスポンス: `trading_mode`, `security_firm`, `market`, `currency`, `allowed_order_types`。

PUT /api/system-settings

- システム設定を更新する。指定された項目のみ部分更新。
- Body（すべて省略可）: `trading_mode`, `security_firm`, `market`, `currency`, `allowed_order_types`。

## 監視銘柄

GET /api/watchlist/

- 登録されている監視銘柄の一覧を返す。
- 有効/無効の概念は戦略セット側で管理するため、このエンドポイントでは全件返す。

POST /api/watchlist/

- 新しい銘柄を監視リストに追加する。
- Body: `symbol`（市場プレフィックス付き）, `name`, `market`（デフォルト US）。
- 同一シンボルは重複登録不可（409）。

DELETE /api/watchlist/{item_id}

- 指定銘柄を監視リストから削除する。

## 戦略

GET /api/strategies/

- 登録されている全戦略設定を返す。
- 有効/無効の概念は戦略セット側で管理するため、このエンドポイントでは全件返す。

POST /api/strategies/

- 新しい戦略設定を登録する。
- Body: `name`, `strategy_type`（例: sma_crossover）, `parameters`（JSONB）。

PATCH /api/strategies/{config_id}

- 指定戦略設定のパラメータ、名前を部分的に更新する。

DELETE /api/strategies/{config_id}

- 指定戦略設定を削除する。

## 戦略セット

戦略セットは、登録済みの戦略設定と監視銘柄を束ねて運用単位とする機能。同時に1セットのみ有効化可能。有効セットがない場合は全戦略×全監視銘柄で動作（後方互換）。

### セット本体

GET /api/strategy-sets/

- 全戦略セットの一覧を返す。戦略数・銘柄数を含む。

POST /api/strategy-sets/

- 新しい戦略セットを作成する。
- Body: `name`, `description`（任意）, `enabled`（trueにすると他セット自動無効化）。

GET /api/strategy-sets/{set_id}

- 指定セットの詳細（基本情報＋紐づく戦略一覧＋監視銘柄一覧）を返す。

PATCH /api/strategy-sets/{set_id}

- 指定セットの名前、説明、有効フラグを更新。

DELETE /api/strategy-sets/{set_id}

- 指定セットと紐づく全戦略・銘柄を削除。

POST /api/strategy-sets/{set_id}/activate

- 指定セットを有効化し、他セットをすべて無効化。

### セット内戦略

GET /api/strategy-sets/{set_id}/strategies

- セットに紐づく戦略一覧を返す。

POST /api/strategy-sets/{set_id}/strategies

- 登録済み StrategyConfig をID指定でセットに追加。
- Body: `strategy_config_id`。

PATCH /api/strategy-sets/{set_id}/strategies/{item_id}

- セット内の戦略の有効/無効を更新。
- Body: `enabled`。

DELETE /api/strategy-sets/{set_id}/strategies/{item_id}

- セットから戦略を外す（StrategyConfig自体は削除されない）。

### セット内監視銘柄

GET /api/strategy-sets/{set_id}/symbols

- セットに紐づく監視銘柄一覧を返す。

POST /api/strategy-sets/{set_id}/symbols

- 登録済み WatchlistItem をID指定でセットに追加。
- Body: `watchlist_item_id`。

DELETE /api/strategy-sets/{set_id}/symbols/{item_id}

- セットから監視銘柄を外す（WatchlistItem自体は削除されない）。

## シグナル

GET /api/signals/evaluate

- 指定銘柄に対して有効な戦略を適用し、一次判定と二次判定（AI信頼度スコア）の結果を返す。
- 対応戦略タイプ: `rsi`, `macd`, `squeeze_breakout`, `ema_pullback`, `vwap_reversion`, `orb_breakout`（後方互換のため `sma_crossover`, `bollinger` も維持）。
- クエリ: `symbol`（必須）, `strategy_type`（既定 `sma_crossover`）, `ktype`（既定 `K_DAY`）。
- レスポンス: `SignalConfidence` — `SignalResult` の全フィールド（`rsi_value`, `bb_*`, `macd_*`, `vwap_value`, `orb_high`, `orb_low`, `ema_value`, `score` など）に加え、`confidence_score`, `ai_reasoning`, `ai_available` を含む。
- 全戦略の BUY/SELL 出力には共通フィルタ（出来高 1.5 倍、ATR%≤3%、同足 EMA50 トレンド一致）が自動適用される。同銘柄で複数戦略のシグナルが立った場合は信頼度スコアで 1 本に集約され、対立は HOLD に倒される。

## 紙取引（paper-trade）

**環境選択**: 全 paper-trade API は `system_setting.trading_mode` に従って paper（SIMULATE）または live（REAL）環境を使用する。paper モードでも moomoo OpenD の SIMULATE 環境経由で注文が執行される（ローカル完結ではない）。

**注文セッション**:
- live: 既定で `session=Session.ALL`。
- paper: 既定はセッション未指定（RTH相当）。
- ただし US margin paper 口座（`sim_acc_type=STOCK_AND_OPTION`）で ETH が許可される場合、シグナル売買・損切利確ともに `session=ETH` + `NORMAL` 注文で発行する。

POST /api/paper/orders

- 模擬注文を発行し、バリデーションと約定シミュレーションを一括実行する。
- Body: `symbol`, `side` (BUY/SELL), `order_type` (MARKET/LIMIT/NORMAL), `qty`, `limit_price` (LIMIT時必須), `session`（任意, `RTH/ETH/ALL/NONE`）, `confirmed`（live モード時に true 必須）, `idempotency_key`（重複発注防止用の冪等性キー）, `strategy_name`（戦略名）。
- live モード時、`confirmed: false` では発注されず `CONFIRMATION_REQUIRED` が返る。
- paper モードでは `confirmed` は無視される。
- `idempotency_key` を指定すると同一キーの重複発注が防止される（既存注文が返る）。
- バリデーション: 資金余力、ポジション上限、二重発注、保有数量をチェック。
- MARKET 注文は即時約定、LIMIT 注文は条件一致時に約定、条件不一致時は PENDING。
- 部分約定時は `PARTIAL` ステータス、`filled_qty` < `qty` となり、未約定残は再評価可能。

DELETE /api/paper/orders/{order_id}

- 指定注文をキャンセルする。
- キャンセル可能なのは PENDING または PARTIAL 状態の注文のみ。
- FILLED / CANCELED / REJECTED 状態の注文はキャンセル不可。

GET /api/paper/orders

- 発行済みの全注文を**新しい順**で返す。
- **デフォルトは moomoo からリアルタイム取得する。** `order_list_query()` を使用。
- moomoo の `create_time` を基準に降順ソート。
- クエリ: `source`（`broker`=デフォルト、moomooから直接取得。`local`=ローカルDBから取得）。

POST /api/paper/orders/evaluate

- PENDING 状態の全注文を現在価格で再評価し、条件を満たせば約定させる。

GET /api/paper/positions

- 保有中の全ポジションと資金サマリを返す。
- **デフォルトは moomoo から直接取得し、moomooアプリと同一の値を表示する。**
- クエリ: `source`（`broker`=デフォルト、moomoo直接取得。`local`=DB+現在価格）。
- `positions` は `symbol` 昇順で返す。
- 各ポジション: `id`, `symbol`, `qty`（正=買い/負=空売り）, `avg_cost_price`, `current_price`（moomoo nominal_price）, `market_value`（時価評価額）, `unrealized_pl`（評価損益）, `pl_ratio`（評価損益率）, `today_pl_val`（本日損益）, `pending_qty`（未約定数量）, `auto_trade_enabled`（自動売買対象フラグ）, `updated_at`。
- レスポンス: `positions[]`, `total_market_value`, `available_cash`（預り金）, `total_assets`（資産総額）, `account_market_val`（口座時価評価額）, `account_unrealized_pl`（口座評価損益）, `message`。

PATCH /api/paper/positions/{symbol}/auto-trade

- 指定銘柄の自動売買対象フラグを更新する。
- Body: `auto_trade_enabled`（true=自動売買対象、false=自動売買対象外）。
- `false` の銘柄は、取引ループの自動発注および自動損切/利確の対象外となる。
- レスポンス: `symbol`, `auto_trade_enabled`, `message`。

POST /api/paper/sync-positions

- moomoo のポジションでローカルDBの `paper_positions` を上書き同期する。
- moomoo に存在しないローカルポジションは削除される（moomoo が正）。
- レスポンス: `status`, `added[]`, `updated[]`, `removed[]`（各アイテムは `symbol`, `action`, `old_qty`, `new_qty`, `old_cost_price`, `new_cost_price`）。

POST /api/paper/sync-orders

- moomoo の当日注文を取得し、ローカルDBの `orders` テーブルと同期する。
- 未登録の注文は新規作成、既存注文はステータス・約定数量を更新する。
- レスポンス: `status`, `created[]`, `updated[]`, `unchanged_count`。

POST /api/paper/check-risk

- 全保有ポジションを現在価格で評価し、損切・利確の閾値（BotSetting の stop_loss_pct / take_profit_pct）に達したものを自動決済する。
- 日次実現損益と最大損失上限も返す。

POST /api/paper/emergency-stop

- 緊急停止を有効化し、全保有ポジションを成行決済する。以降の新規注文はリジェクトされる。
- クエリ: `reason`（停止理由）, `activate`（true=有効化, false=解除）。

POST /api/paper/close-all-positions

- 保有中の全ポジションを成行決済する。市場終了前の手仕舞いに使用。
- クエリ: `reason`（決済理由、デフォルト "session_close"）。
- レスポンス: `closed_count`, `failed_count`, `closed_symbols`, `failed_symbols`, `reason`。

## 損益

GET /api/pnl/today

- 本日または指定日の実現損益、評価損益、損益合計、資産総額、取引数、勝率を返す。
- **取引日は ET 4:00（プレマーケット開始）を区切りとする**（サマータイム自動判定）。
- クエリ: `date`（YYYY-MM-DD, 省略時は本日）。
- レスポンス: `date`, `realized_pl`, `unrealized_pl`, `total_pl`, `total_trades`, `winning_trades`, `total_assets`, `account_growth`（損益合計=資産総額-基準元本）, `realized_pl_account`（損益合計-評価損益）, `prev_day_assets`, `day_change`（資産総額の前日差）。
- moomoo優先ルール:
  - `total_pl`: ポジション一覧の `today_pl_val` 合計（`qty=0` 行も含む）
  - `unrealized_pl`: ポジション一覧の `pl_val` 合計（`qty=0` 行も含む）
  - `realized_pl`: `total_pl - unrealized_pl`（推定実現損益）

GET /api/pnl/summary

- 指定期間の損益サマリを返す。
- クエリ: `period`（week / month / all）。
- レスポンス: `realized_pl`, `unrealized_pl`, `total_pl`, `total_trades`, `total_wins`, `win_rate`, `total_assets`, `account_growth`, `realized_pl_account`, `by_symbol[]`, `by_strategy[]`。

GET /api/pnl/by-symbol

- 銘柄別パフォーマンスを返す。全期間の全銘柄対象。

## バックテスト

POST /api/backtest/run

- 過去データに対して戦略のバックテストを実行し、パフォーマンス指標を返す。
- Body: `symbol`, `strategy_type`（デフォルト sma_crossover）, `short_window`, `long_window`, `initial_capital`, `ktype`。
- レスポンス: `total_return_pct`, `total_trades`, `winning_trades`, `losing_trades`, `win_rate`, `profit_factor`, `max_drawdown_pct`, `avg_return_per_trade`, `equity_curve`。

POST /api/backtest/compare

- 複数の短期/長期 MA 期間の組み合わせでバックテストを実行し比較する。
- Body: `symbol`, `strategy_type`, `short_windows[]`, `long_windows[]`, `ktype`。
- レスポンス: `results[]`（総リターン降順）。

## 通知・監査

GET /api/audit-logs

- 全発注・取消・決済操作の監査ログを新しい順に返す。
- クエリ: `event_type`（フィルタ用）, `limit`（デフォルト 100, 最大 500）。
- ログ種別: ORDER_CREATED, ORDER_FILLED, ORDER_PARTIAL, ORDER_CANCELED, ORDER_REJECTED, EMERGENCY_STOP_ACTIVATED, EMERGENCY_STOP_DEACTIVATED, STOP_LOSS_TRIGGERED, TAKE_PROFIT_TRIGGERED, MODE_CHANGE, POSITION_CLOSED。
