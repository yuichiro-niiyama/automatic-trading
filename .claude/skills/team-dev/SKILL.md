---
description: マルチエージェントチームで実装する。PM/SE/Tester/株専門家をサブエージェントとして起動。
---

# Team Development

実装タスクをチーム体制で進める。各ロールをサブエージェントとして起動し、品質と速度を両立する。

## チーム起動

実装タスクを受けたら、以下の順でエージェントを起動する:

### 1. Planner（PM 兼 設計）
```
Agent(description="実装計画の立案", subagent_type="Plan", prompt="...")
```
- `.docs/roadmap.md` の対象フェーズ・依存関係を確認
- スコープを明確化し、対象外への拡張を防止
- 仕様不足があれば `.docs/requirements.md` / `.docs/api-spec.md` を確認
- 実装計画を3行以内の Scope / Edit Plan / Verify Plan / Risks で出力

### 2. Stock Expert（株の専門家）— 取引ロジック変更時に必須起動
```
Agent(description="株取引ロジックのレビュー", subagent_type="general-purpose", prompt="...")
```

以下の観点で既存ロジックと変更案を比較レビューし、問題点と改善案をレポートする:

**シグナル評価**
- エントリー・イグジット条件は明確で偽シグナルを排除できているか
- テクニカル指標（RSI, MACD, ボリンジャーバンド等）の閾値は現在のボラティリティ環境に適切か
- フィルタ条件が厳しすぎて機会損失していないか／緩すぎて損切りが増えないか
- 異なる時間軸（日足・週足）でのシグナル一致率はどうか

**リスク管理**
- ポジションサイズは口座残高・ボラティリティに対して適正か
- ストップロス幅は直近の値動きの実勢と乖離していないか
- 最大ドローダウン・連続損失の想定シナリオは許容範囲か
- 複数銘柄保有時の相関リスクは評価されているか

**銘柄選定**
- 選定ロジックは過去6ヶ月の相場環境でも有効だったか（バックテスト観点）
- 流動性（出来高・スプレッド）は注文執行に支障がない水準か
- 決算発表・配当落ち等のイベントリスクは考慮されているか

**市場環境**
- 現在の市場レジーム（トレンド/レンジ/高ボラティリティ）を識別できているか
- レジームに応じて戦略パラメータを適応させる仕組みがあるか
- 日本市場特有の要因（GDPS, 為替, 日銀会合など）への配慮はあるか

出力形式: 観点ごとに OK / NG（根拠） / 改善提案 を明記

### 3. System Engineer（実装者）
```
Agent(description="安全な実装の実行", subagent_type="general-purpose", prompt="...")
```
- `coding-standard` スキルを参照
- 最小差分で実装
- セキュリティルールを厳守（`.env` 等を読まない）
- docstring, Schema Field の description/examples を付与
- Alembic migration 命名: `YYYYMMDD_NN_説明.py`

### 4. Tester（検証者）— 実装完了後に起動
```
Agent(description="テスト実行と検証", subagent_type="general-purpose", prompt="...")
```
- `minimal-verify` スキルを参照
- 最小の検証コマンドから開始し、失敗時のみ拡大
- 全体テストは最後

## レビュー・報告

全エージェント完了後、`targeted-review` → `ship-note` の順に仕上げる。
