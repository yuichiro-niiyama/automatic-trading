# プロジェクト概要

## 目的

moomoo証券の API / OpenD を利用し、米国株のデイトレード自動売買Botを構築する。
バックエンドは FastAPI を採用し、ペーパートレード・実売買の両モードに対応。

## 現在の状況

- Phase1-5 完了、Phase6 高度化を進行中
- 詳細な進捗は `.docs/roadmap.md` を参照

## 実装済み

- FastAPI + PostgreSQL + Docker Compose 基盤
- moomoo/OpenD 接続（口座、株価、注文、約定、ポジション）
- 紙取引（paper-trade）— 模擬注文→約定シミュレーション→ポジション管理
- 実売買（live-trade）— 確認フラグ、二重発注防止、リスク管理
- リスク管理（損切・利確・日次損失上限・緊急停止・ポジション数上限・資金配分）
- バックテスト（単一戦略・複数戦略比較）
- AI補助判定の枠組み（SecondaryJudge + SignalConfidence）
- 管理UI（フロントエンド: `../automatic-trading-frontend`）
- マルチエージェントチーム開発（`team-dev` スキル）

## 未完了

- AI補助判定のAI本体組み込み
- クラウド運用（AWS/GCP デプロイ）
- スケジューラ（市場時間自動起動・停止）

## 関連ドキュメント

- `.docs/requirements.md` — 必要機能一覧
- `.docs/architecture.md` — システム構成
- `.docs/api-spec.md` — API 仕様
- `.docs/database.md` — DB 設計
- `.docs/roadmap.md` — 開発ロードマップ
- `.docs/operations.md` — 実売買運用手順
- `.claude/CLAUDE.md` — AI 実行ポリシー
