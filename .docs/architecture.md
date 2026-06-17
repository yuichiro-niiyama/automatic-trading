# システム構成

## レイヤ構成

```
app/
  api/v1/           # REST エンドポイント（リクエスト処理のみ）
  services/         # 業務ロジック（サブパッケージで責務分割）
    broker/         # moomoo/OpenD 連携（BrokerService 実装）
  clients/          # 外部 SDK ラッパー（MoomooClient。業務ロジックではない）
  domain/           # ドメインオブジェクト・ポリシー（TradingProfile 等）
  infrastructure/   # 横断インフラ（キャッシュ等）
  repositories/     # DB アクセス
  models/           # SQLAlchemy ORM モデル
  schemas/          # Pydantic リクエスト/レスポンス DTO
  core/             # 設定、DB接続、ロギング
  interfaces/       # BrokerGateway 等の抽象インターフェース
  factories/        # BrokerFactory 等の生成
  strategies/       # 戦略 evaluator（StrategyRegistry）
```

### services/ のディレクトリ分け（2026-06 時点）

| パス | 内容 |
|------|------|
| `clients/` | MoomooClient（OpenD / SDK） |
| `domain/` | TradingProfile, TradingModePolicy |
| `infrastructure/` | cache, audit, notification, health |
| `services/broker/` | BrokerService 実装と SDK サブモジュール |
| `services/trading/` | TradingService, TradingLoop, RiskService, 建玉ガード, 注文サイズ等 |
| `services/analytics/` | TradeAnalyticsService, position_lot_linking |
| `services/config/` | Bot, ウォッチリスト, 戦略設定, 戦略セット, システム設定 |
| `services/signal/` | SignalService（一次判定） |
| `services/pnl/` | PnlService, market_time, realized_pl, position_pl, aggregation |
| `services/market/` | MarketDataService（API 向け薄いラッパー） |
| `services/backtest/` | BacktestService |

`services/` 直下に `.py` は **`__init__.py` のみ**（フラット配置は廃止）。

## 主要コンポーネント

| コンポーネント | ファイル | 役割 |
|---|---|---|
| BrokerGateway / BrokerService | interfaces/broker_gateway.py, services/broker/service.py | moomoo/OpenD 接続、口座、注文、約定、ポジション取得（SDK 正） |
| MoomooClient | clients/moomoo_client.py | OpenD 接続・SDK コンテキスト（クライアント層） |
| broker.sdk_payload | services/broker/sdk_payload.py | SDK 戻り値の正規化・エラーメッセージ整形 |
| broker.account_resolver | services/broker/account_resolver.py | 口座 ID（acc_id）解決・優先順位ソート |
| broker.market_data | services/broker/market_data.py | スナップショット・ローソク足・現在価格取得 |
| broker.order_execution | services/broker/order_execution.py | 注文発行・キャンセル・当日ステータス照会 |
| broker.trade_queries | services/broker/trade_queries.py | ポジション・注文・約定の読み取り照会 |
| broker.diagnostics | services/broker/diagnostics.py | API 向け読み取り専用 Broker 診断 |
| BrokerFactory | factories/broker_factory.py | DB 設定を反映した BrokerGateway 生成。モード切替時にキャッシュ無効化 |
| TradingProfile | domain/trading_profile.py | モード依存設定（trade_env, security_firm, market, currency）の不変値オブジェクト |
| TradingModePolicy | domain/trading_mode_policy.py | paper/live 別の注文・セッション方針 |
| SettingCache | infrastructure/cache.py | TTL 付きインメモリキャッシュ |
| TradingService | services/trading/service.py | paper/live 共通の注文・ポジション API |
| TradingLoop | services/trading/loop.py | シグナル評価サイクル |
| RiskService | services/trading/risk.py | 損切・利確・緊急停止 |
| SymbolExposureGuard | services/trading/symbol_exposure_guard.py | 新規建玉拒否の単一関門 |
| TradeAnalyticsService | services/analytics/service.py | 取引分析イベント・チューニング集計 |
| position_lot_linking | services/analytics/position_lot_linking.py | closed_lots によるロット突合 |
| SignalService | services/signal/service.py | 6戦略の一次判定・フィルタ |
| BotService | services/config/bot.py | モード切替・Bot 状態 |
| WatchlistService | services/config/watchlist.py | 監視銘柄 CRUD |
| StrategyConfigService | services/config/strategy.py | 戦略設定 CRUD |
| StrategySetService | services/config/strategy_set.py | 戦略セット CRUD |
| SystemSettingsService | services/config/system_settings.py | システム設定 |
| MarketDataService | services/market/service.py | API 向けマーケットデータ |
| PnlService | services/pnl/service.py | 損益集計（公開 API） |
| pnl.realized_pl | services/pnl/realized_pl.py | 注文履歴から実現損益再構築 |
| pnl.position_pl | services/pnl/position_pl.py | ポジション・口座から含み損益 |
| pnl.market_time | services/pnl/market_time.py | ET 4:00 区切りの取引日時刻 |
| broker.connection | services/broker/connection.py | OpenD / SDK 接続確認 |
| broker.account_queries | services/broker/account_queries.py | 口座・権限照会 |
| broker.account_capability_queries | services/broker/account_capability_queries.py | 取引可能数量・注文種別照会 |
| trading.loop_cycle | services/trading/loop_cycle.py | 1サイクルのシグナル評価・発注 |
| trading.fill_recording | services/trading/fill_recording.py | 約定記録・建玉意図解決 |
| trading.order_placement | services/trading/order_placement.py | 注文発行オーケストレーション |
| analytics.tuning_summary | services/analytics/tuning_summary.py | チューニング集計 |
| analytics.maintenance | services/analytics/maintenance.py | ロット紐付け修復 |
| analytics.event_recording | services/analytics/event_recording.py | 分析イベント記録・idempotency |
| analytics.lot_planning | services/analytics/lot_planning.py | closed_lots 計画・未突合建玉 |
| BacktestService | services/backtest/service.py | バックテスト |
| AuditService | infrastructure/audit.py | 監査ログ |
| NotificationService | infrastructure/notification.py | 通知 |
| StrategyRegistry | strategies/registry.py | strategy_type → evaluator の登録 |
| HealthService | infrastructure/health.py | ヘルスチェック |

## 稼働モード

- **paper**: 模擬取引。moomoo OpenD SIMULATE 環境経由で注文執行。既定証券会社 `FUTUINC`。
- **live**: 実売買。moomoo 経由で実際に発注。`confirmed: true` が必須。既定証券会社 `FUTUJP`。
- 取引モード・証券会社・市場・通貨は `system_settings`（DB）で管理。未設定時はコード内デフォルト。
- `.env` は OpenD 接続（`MOOMOO_OPEND_HOST/PORT`）と DB 接続のみ。
- `PATCH /api/bot/mode` または `PATCH /api/system/settings` で live 化する場合、`confirmed: true` が必須。

## データストア

- **PostgreSQL**: 戦略・Bot 設定・auto_trade フラグ等のプロジェクト固有設定
- **moomoo SDK**: 注文・ポジション・約定・口座の正（リアルタイム取得）
- **SettingCache**: TTL 付きインメモリキャッシュ。bot_setting / system_setting / watchlist / strategy の読み取りを高速化

## ER概要

```
system_settings (1) ─── 証券会社接続・取引モード
bot_settings (1) ─── リスク設定・自動運転・緊急停止状態
watchlist_items ───< 監視銘柄マスタ（戦略セットから参照）
strategy_configs ───< 戦略マスタ（戦略セットから参照）
strategy_sets ───< strategy_set_strategies >─── strategy_configs
strategy_sets ───< strategy_set_symbols >─── watchlist_items
paper_positions ─── auto_trade_enabled フラグのみ (symbol + trading_mode で一意)
audit_logs ───< 操作監査ログ
```

## 共通フィルタ層

`app/strategies/filters.py` の `apply_common_filters` で全シグナルに適用する。パラメータは戦略の `parameters` JSONB で個別上書き可。

| フィルタ | パラメータキー | 既定値 | 説明 |
|---|---|---|---|
| 出来高 | `volume_multiplier` | 1.0 | 当日イントラデイ足の平均 × N 倍以上を要求。0 で無効化 |
| ATR% | `max_atr_pct` | 3.0 | ATR/終値 × 100 が上限以下のみ通過 |
| トレンド | `trend_window` | 50 | EMA(N) とシグナル方向の一致を確認。0 で無効化 |

## API設計ルール

- 全エンドポイントは `/api/**` 配下
- Swagger UI: `/api/docs`
- OpenAPI JSON: `/api/openapi.json`
- 注文・ポジション・約定: `/api/trading/*`（paper/live 共通、moomoo SDK 正）
- 接続診断・口座権限: `/api/broker/*`（trading データの重複取得は行わない）
- **GET は読み取り専用**（集計表示で DB 修復しない）。メンテナンスは CLI / 取引ループの明示処理のみ

## 取引オーケストレーション（責務）

```
TradingLoop          … シグナル評価・サイクル制御（1銘柄1シグナル/サイクル）
  └─ TradingService.place_order(position_intent=…)  … 発注＋分析記録
       └─ SymbolExposureGuard                      … 新規建玉の拒否（ここだけ）
TradeAnalyticsService … イベント記録・集計（修復は run_lot_link_maintenance）
```

---

## 全コード正常化ロードマップ

**対象は一部の取引分析だけではない。** 次をすべて含む。

| 領域 | ファイル数目安 | 内容 |
|------|----------------|------|
| `app/api/` | 15 | エンドポイント（リクエスト処理のみに限定） |
| `app/services/` | 23 | 業務ロジックの正 |
| `app/repositories/` | 11 | DB アクセスのみ |
| `app/models/` | 12 | ORM |
| `app/schemas/` | 18 | Pydantic（全 Field に description） |
| `app/strategies/` | 14 | 戦略 evaluator |
| `app/core/` `factories/` `interfaces/` | 10 | 設定・生成・抽象 |
| `tests/` | 約 30 | 規約どおり `tests/test_*.py` |
| `scripts/` | 約 10 | CLI（API と同じ責務分離） |
| `.docs/` | 9 | `api-spec.md` 等、実装と一致必須 |
| フロント（兄弟 repo） | — | API 変更時は連動確認（2026-06 同期済み） |

参照規約: `.claude/skills/coding-standard/SKILL.md`（Docstring / Schema / レイヤー / 型 / テスト / ドキュメント）

### 現状監査（2026-06 時点・抜粋）

| 規約 | 違反の例 | 対象ファイル数 |
|------|----------|----------------|
| API は Service 経由のみ | ~~`WatchlistRepository` / `StrategyConfigRepository` / `StrategySet*Repository` を API から直接呼ぶ~~ | ~~`watchlist.py`, `strategy.py`, `strategy_set.py`~~ **是正済** |
| API は Broker 直結禁止 | ~~`BrokerFactory.create` を `market.py` / `broker.py` から直接~~ | ~~`market.py`, `broker.py`, `system.py`~~ **是正済** |
| 巨大ファイル（500行超） | 責務過多・変更影響が追えない | **是正済**（最大 `broker/service.py` 485 行） |
| GET は読み取り専用 | 集計 API 内での暗黙 `repair_*`（**是正済**） | `analytics.py` |
| 重複ガード | ループと `place_order` の二重チェック（**ループ側は是正済**） | `trading/loop.py` |
| ドキュメント未同期 | 実装済み API・`position_intent`・メンテ CLI | `api-spec.md`（**同期済**） |
| 型 `Optional` 統一 | `X \| None` 残存 | `app/` は概ね OK |
| Docstring / 処理コメント | メソッド内コメント不足 | **2026-06-17 全 `app/` 走査・是正済** |

**残タスク:** なし（フロントエンド連動は兄弟 repo で同期済み）。

### フェーズ進捗（2026-06-17 最終）

| フェーズ | 状態 | 備考 |
|----------|------|------|
| **1. ドキュメント正** | **完了** | `architecture.md` / `api-spec.md` / `database.md` / `operations.md` 同期 |
| **2. API 層** | **完了** | 全 `app/api/v1/*.py` から Repository / BrokerFactory 直結を排除 |
| **3. 巨大サービス解体** | **完了** | 全 `app/**/*.py` 500 行未満（最大 485 行） |
| **4. 取引経路一本化** | **完了** | `position_intent` / `closed_lots` / `SymbolExposureGuard` |
| **5. テスト** | **完了** | `pytest -q` 226 passed。層別方針は下記 |
| **6. scripts** | **完了** | CLI は `TradeAnalyticsService` 等を直接呼ぶ（API と同契約）。Taskfile 経由 |
| **6. フロント** | **完了** | `automatic-trading-frontend`: `position_intent` / `auto_trade` / 分析 details 表示、`npm run build` 通過 |

### 完了定義チェックリスト（PM / Manager レビュー必須）

コード変更を「完了」と言う前に、実装者だけでなくレビュー担当が以下を確認する。

| # | 項目 | 不合格例 |
|---|------|----------|
| 1 | 全 public メソッドに `Args` / `Returns` / `Raises`（該当時） | 説明1行のみ |
| 2 | 分岐・副作用・キャッシュ無効化に処理コメント | メソッド名だけで意図を推測させる |
| 3 | 型は `Optional[X]` 統一 | `X \| None` |
| 4 | `pytest -q` 全通過 | 未実行・部分のみ |
| 5 | `.docs/` と実装の一致 | API 変更のみで doc 未更新 |
| 6 | レイヤー違反なし（API→Service→Repository） | API から Repository 直叩き |

**負債は SE だけに押し付けない。** Manager は上記チェックリストでマージ前レビューする（`targeted-review` Skill）。

### テスト配置方針（フェーズ5）

| 層 | 配置 | 例 |
|----|------|-----|
| Service | `tests/test_*_service.py` | `test_pnl_service.py`, `test_config_services.py` |
| API | `tests/test_api_*.py` または統合 | FastAPI TestClient |
| Repository | Service テストから間接検証 | 単体は最小限 |
| 取引経路 | `test_trading_*`, `test_trade_analytics.py` | ガード・ロット紐付け |

実行: `task test`（`docker compose exec api python -m pytest -q`）

### フェーズ（プロジェクト全体・順序固定）

バグ修正や機能追加より **先に** こちらを完了する。フェーズを飛ばさない。

| フェーズ | 内容 | 完了の定義 |
|----------|------|------------|
| **0. 凍結** | 新ガード・新 repair・新スクリプトの追加禁止 | 変更は正常化 PR のみ |
| **1. ドキュメント正** | `.docs/api-spec.md` を全エンドポイントと一致、`architecture.md` を実装と一致 | ドキュメントだけ読んで挙動が予測できる |
| **2. API 層** | 全 `app/api/v1/*.py` から Repository / BrokerFactory 直結を排除し Service へ | API ファイルは Depends + Service 呼び出し + HTTP 変換のみ |
| **3. 巨大サービス解体** | 500行超を責務単位で分割（**新規ファイルは Service 境界にのみ**） | 1ファイル 1責務、循環 import なし |
| **4. 取引経路一本化** | 建玉記録 = `position_intent` + `closed_lots`、拒否 = `SymbolExposureGuard` のみ | 同じことをするコードパスが 1 本 |
| **5. テスト** | 層ごとのテスト配置見直し、E2E は最小 | `pytest -q` 全通過 + 層別カバレッジ方針を文書化 |
| **6. scripts / フロント** | CLI と UI が API・Service と同じ契約を使う | 二重実装なし |

### やらないこと（正常化中）

- 症状だけのバグパッチを先に入れる
- 説明のないファイル・モジュールの追加
- GET / 集計処理での DB 書き換え
- ドキュメントを更新せずに API / Schema を変える

### 進捗の見方

正常化は **1 PR で終わらない**。フェーズごとに「何ファイルを触ったか」「規約違反が何件減ったか」を残す。  
直近: 正常化ロードマップ フェーズ1〜5・scripts 完了。`app/` 全ファイル 500 行未満、Docstring/処理コメント監査済み、`pytest -q` 226 passed。
