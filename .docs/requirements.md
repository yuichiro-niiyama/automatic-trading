# 必要機能一覧

## 前提

- moomoo証券 API / OpenD を利用した米国株デイトレード自動売買システム。
- 実装状況の詳細は `.docs/roadmap.md` を参照。

## 体制と進め方

- プロジェクトは **Owner（オーナー）+ Manager + US Day Trader + SE + Tester** のチーム体制（`AGENTS.md` 参照）。
- サブエージェント定義: `.cursor/agents/`（Cursor）/ `.claude/agents/`（Claude Code）。一覧は `AGENTS.md`。
- 実装・取引ロジック変更時は **最初に `team-manager` がタスクボードを出し**、`us-day-trader` → Owner → `system-engineer` → `team-tester` の順で委譲（ユーザーが明示しなくてよい）。
- 手順の正: `.cursor/agents/` / `.claude/agents/`。Claude は `CLAUDE.md`、Cursor は `.cursor/rules/team-agents.mdc`。
- トークン節約: `us-day-trader` / `team-tester` は `model: haiku`。Manager が対象パスを固定。
- 変更報告は「目的・影響・検証結果」を短く。本番 live・大きなパラ変更は Owner 承認必須。

## MVP（完了）

- [x] FastAPI + PostgreSQL + Docker Compose 基盤
- [x] moomoo/OpenD 接続（口座情報、株価、注文、約定、ポジション）
- [x] マーケットデータ取得（株価、気配値、ローソク足）
- [x] 紙取引（paper-trade）— moomoo SIMULATE 環境経由の注文・約定・ポジション管理（SDK 正）
- [x] リスク管理（損切・利確、日次損失上限、緊急停止）
- [x] 実売買モード（live-trade、確認フラグ、二重発注防止）
- [x] 損益レポート（日次・銘柄別・戦略別）
- [x] バックテスト（単一・比較）
- [x] 監視銘柄・戦略パラメータ管理
- [x] 管理UI（ダッシュボード、手動操作、設定画面）
- [x] 複数銘柄同時運用（ポジション数上限、資金配分上限）
- [x] AI補助判定の枠組み（SecondaryJudge + SignalConfidence、AI本体は未実装）

## 未完了・将来検討

### インフラ
- [ ] クラウド運用（AWS/GCP デプロイ、監視、バックアップ）
- [ ] スケジューラ（市場時間に応じた自動起動・停止）

### 高度化
- [ ] AI補助判定のAI本体組み込み
- [x] 追加戦略：RSI 改 / MACD 改 / Squeeze Breakout / EMA Pullback / VWAP Reversion / ORB（旧 SMA・旧 Bollinger 逆張りはリタイア）
- [x] 共通フィルタ層：出来高 1.5 倍 / ATR% ≤ 3% / 同足 EMA50 トレンド一致
- [x] 同銘柄の複数戦略シグナル衝突制御（信頼度スコア集約・対立は HOLD）
- [ ] トレーリングストップ
- [ ] 連敗時自動停止

### 運用
- [ ] Discord/Slack/メール通知の切り替え
- [ ] CSV エクスポート
- [ ] 手数料・為替・税金の扱い
