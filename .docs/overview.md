# プロジェクト概要

## 目的

moomoo証券の API / OpenD を利用し、米国株のデイトレード自動売買Botを構築する。
バックエンドは FastAPI を採用し、ペーパートレード・実売買の両モードに対応。

## 現在の状況

- Phase1-5 完了、Phase6 高度化を進行中
- デイトレプロ設定（小額資金向け高ボラ銘柄＋VWAP/ORB戦略）が稼働中
- 詳細な進捗は `.docs/roadmap.md` を参照

## 実装済み

- FastAPI + PostgreSQL + Docker Compose 基盤
- moomoo/OpenD 接続（口座、株価、注文、約定、ポジション）
- 紙取引（paper-trade）— moomoo SIMULATE 環境経由の注文・約定・ポジション（SDK 正）
- 実売買（live-trade）— 確認フラグ、二重発注防止、リスク管理
- リスク管理（損切・利確・日次損失上限・緊急停止・ポジション数上限・資金配分）
- バックテスト（単一戦略・複数戦略比較）
- AI補助判定の枠組み（SecondaryJudge + SignalConfidence）
- 管理UI（フロントエンド: `../automatic-trading-frontend`）
- マルチエージェントチーム開発（`team-manager` がデフォルトでタスク分担、`.claude/agents/`）
- 共通フィルタのパラメータを戦略ごとに DB で設定可能（`volume_multiplier` / `max_atr_pct` / `trend_window`）
- 出来高フィルタを当日イントラデイ足のみで算出するロジック（U字型出来高を考慮）
- 診断・設定スクリプト（`scripts/verify_signals.py` / `scripts/adjust_filters.py`）
- 戦略セット機能 — 登録済み戦略＋監視銘柄をセットに束ね、ワンクリックで運用切替。有効/無効はセット側で管理
- **Broker 正リファクタ** — `orders` テーブル削除、moomoo SDK を注文・ポジションの正とする
- **`/api/trading/*`** — paper/live 統合 API（旧 `/api/paper/*` を置換）
- **`/api/broker/*` 縮小** — 接続確認・口座権限チェック専用（positions/orders/executions は trading へ）
- **TradingProfile / BrokerGateway / BrokerFactory** — モード依存設定の集約と broker 抽象化
- **設定の DB 管理** — 取引プロファイルは `system_settings`、`.env` は OpenD/DB 接続のみ
- **戦略分離** — `app/strategies/` に evaluator を配置（StrategyRegistry）

## デイトレプロ設定（戦略セットで管理）

| 項目 | 値 |
|---|---|
| セット名 | デイトレプロ |
| 監視銘柄 | SOFI / MARA / NIO / RIOT / LCID / F |
| 戦略1 | VWAPリバージョン（5分足）— trend_window=0 |
| 戦略2 | ORBブレイクアウト（5分足）— trend_window=50 |
| 出来高フィルタ | 無効（volume_multiplier=0）|
| ATRフィルタ | 有効（max_atr_pct=3.0%）|
| 資金規模 | 約$330（max_positions=1、qty=30） |
| リスク上限 | stop_loss=1%、take_profit=2%、max_daily_loss=$7 |

## 未完了

- AI補助判定のAI本体組み込み
- クラウド運用（AWS/GCP デプロイ）
- スケジューラ（市場時間自動起動・停止）
- 出来高フィルタの時間帯考慮ロジック（開場ラッシュ期を除外した比較）

## 関連ドキュメント

- `.docs/requirements.md` — 必要機能一覧
- `.docs/architecture.md` — システム構成
- `.docs/api-spec.md` — API 仕様
- `.docs/database.md` — DB 設計
- `.docs/roadmap.md` — 開発ロードマップ
- `.docs/operations.md` — 実売買運用手順
- `.claude/CLAUDE.md` — AI 実行ポリシー
