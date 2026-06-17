"""注文前リスクガード。RiskService から切り出した。"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from app.services.trading import entry_attribution
from app.services.pnl.service import PnlService
from app.services.broker.order_helpers import filter_open_orders
from app.services.trading.risk import RiskCheckResult

if TYPE_CHECKING:
    from app.services.trading.risk import RiskService


class RiskOrderGuards:
    """注文前のポジション数・資金配分・ナンピン禁止チェック。"""

    def __init__(self, service: "RiskService") -> None:
        """Args:
            service: 親 RiskService（リポジトリ・ブローカー参照用）。
        """
        self._svc = service

    def check_before_order(
        self,
        symbol: str = "",
        investment_amount: Decimal = Decimal("0"),
        side: str = "BUY",
    ) -> RiskCheckResult:
        """注文発行前のリスクチェック。

        緊急停止中、日次損失上限超過、ポジション数上限、資金配分上限を検証する。

        Args:
            symbol: 発注対象銘柄（ポジション数・資金配分チェック用）。
            investment_amount: 想定投資額（資金配分チェック用）。
            side: 売買方向（BUY / SELL）。

        Returns:
            RiskCheckResult。
        """
        blocked, reason = entry_attribution.is_entry_blocked(symbol)
        if blocked and side == "BUY":
            return RiskCheckResult(
                passed=False,
                message=reason,
                emergency_stop_active=False,
            )
        # Bot 設定と当日実現損益を取得（緊急停止・日次損失上限の判定に使用）
        state = self._svc.bot_setting_repo.get_latest()
        bot_setting = self._svc.bot_setting_repo.get_latest()

        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        daily_pl = self._svc._compute_daily_realized_pl()

        # 緊急停止フラグが立っていれば即ブロック
        if state.emergency_stop_active:
            return RiskCheckResult(
                passed=False,
                message=f"Emergency stop active: {state.emergency_stop_reason or 'no reason given'}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=True,
            )

        # 日次損失が上限を超えていれば新規注文を拒否
        if max_daily_loss > 0 and daily_pl <= -max_daily_loss:
            return RiskCheckResult(
                passed=False,
                message=f"Daily loss limit exceeded: PL {daily_pl}, limit -{max_daily_loss}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=False,
            )

        # ポジション数上限 → ナンピン禁止 → 資金配分上限の順にチェック
        result = self._svc._check_position_limit(symbol)
        if result is not None:
            return result

        result = self._svc._check_no_pyramiding(symbol, side)
        if result is not None:
            return result

        result = self._svc._check_capital_allocation(symbol, investment_amount)
        if result is not None:
            return result

        return RiskCheckResult(
            passed=True,
            message="ok",
            daily_realized_pl=daily_pl,
            max_daily_loss=max_daily_loss,
            emergency_stop_active=False,
        )

    def _check_position_limit(self, symbol: str) -> Optional[RiskCheckResult]:
        """ポジション数上限をチェックする。

        新規銘柄のエントリー時に、同時保有ポジション数（買い・空売りとも）が
        上限に達していないか確認する。既存ポジションがある銘柄への追加注文はカウントしない。

        Args:
            symbol: 発注対象銘柄。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self._svc.bot_setting_repo.get_latest()
        max_positions = bot_setting.max_positions if bot_setting else 0
        if max_positions <= 0:
            return None

        broker_positions = self._svc._fetch_broker_positions()  # moomoo 直参照
        existing = next((p for p in broker_positions if p.symbol == symbol), None)
        if existing is not None:
            return None  # 既存ポジション（買い・空売りとも）への追加は制限しない

        # 新規銘柄エントリー時のみ同時保有数をカウント
        current_count = len(broker_positions)
        if current_count >= max_positions:
            return RiskCheckResult(
                passed=False,
                message=f"Position limit reached: {current_count}/{max_positions}",
                emergency_stop_active=False,
            )
        return None

    def _check_capital_allocation(
        self, symbol: str, investment_amount: Decimal
    ) -> Optional[RiskCheckResult]:
        """資金配分上限をチェックする。

        1銘柄への投資額が総資産に対する割合上限を超えていないか確認する。

        Args:
            symbol: 発注対象銘柄。
            investment_amount: 想定投資額。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self._svc.bot_setting_repo.get_latest()
        max_pct = bot_setting.max_capital_per_symbol_pct if bot_setting else Decimal("0")
        if max_pct <= 0 or investment_amount <= 0:
            return None

        total_asset = self._svc._budget_capital_base()
        if total_asset <= 0:
            return None

        # 想定投資額が base_capital × max_pct を超えていないか
        alloc_pct = investment_amount / total_asset * 100
        if Decimal(str(alloc_pct)) > max_pct:
            return RiskCheckResult(
                passed=False,
                message=(
                    f"Capital allocation exceeded for {symbol}: "
                    f"{round(float(alloc_pct), 1)}% > {max_pct}%"
                ),
                emergency_stop_active=False,
            )
        return None

    def _budget_capital_base(self) -> Decimal:
        """資金配分・上限計算用の基準元本（USD）。moomoo 口座通貨とは独立。

        Returns:
            bot_settings.base_capital。未設定・0 以下なら Decimal("0")。
        """
        bot_setting = self._svc.bot_setting_repo.get_latest()
        base = bot_setting.base_capital if bot_setting else Decimal("0")
        return base if base > 0 else Decimal("0")

    def _check_no_pyramiding(self, symbol: str, side: str) -> Optional[RiskCheckResult]:
        """同一銘柄への追加買い（ナンピン）を禁止する。

        Args:
            symbol: 発注対象銘柄。
            side: 売買方向（BUY のみチェック対象）。

        Returns:
            ナンピン検出時は RiskCheckResult、問題なければ None。
        """
        if side != "BUY" or not symbol:
            return None
        # ブローカー建玉にロングがあれば追加買い禁止
        for pos in self._svc._fetch_broker_positions():
            if pos.symbol != symbol:
                continue
            if pos.qty > 0:
                return RiskCheckResult(
                    passed=False,
                    message=f"追加買い禁止: {symbol} に既存ロング {pos.qty} 株",
                    emergency_stop_active=False,
                )
            break
        # 未約定の買い注文があれば同様にブロック
        pending_buy = 0.0
        for row in self._svc._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == "BUY":
                pending_buy += float(row.get("qty", 0) or 0)
        if pending_buy > 0:
            return RiskCheckResult(
                passed=False,
                message=f"追加買い禁止: {symbol} に未約定の買い {pending_buy} 株",
                emergency_stop_active=False,
            )
        return None

    def _estimate_total_asset(self) -> Decimal:
        """moomoo 口座情報の total_assets をそのまま返す。

        moomoo の accinfo_query（refresh_cache=True）を正とし、
        手動計算（現金＋時価総額）は行わない。

        Returns:
            moomoo が算出した総資産額。取得失敗時は Decimal("0")。
        """
        if self._svc.runtime_snapshot is not None and self._svc.runtime_snapshot.total_assets is not None:
            return self._svc.runtime_snapshot.total_assets
        # ランタイムスナップショットが無ければブローカー口座照会にフォールバック
        try:
            account = self._svc.broker.get_account_information()
            if account.status == "ok" and account.funds:
                return Decimal(str(account.funds[0].get("total_assets", 0)))
        except Exception:
            pass
        return Decimal("0")

    def _compute_daily_realized_pl(self) -> Decimal:
        """本取引日の実現損益を moomoo 履歴から算出する。

        Returns:
            当日の実現損益（Decimal）。
        """
        return PnlService(self._svc.db, self._svc.settings)._compute_realized_pl()

    def _fetch_open_orders(self) -> list[dict]:
        """moomoo から未決済注文行を取得する。

        Returns:
            未決済注文の辞書リスト。取得失敗時は空リスト。
        """
        resp = self._svc.broker.get_orders(history=False)
        if resp.status != "ok":
            return []
        # 未決済（OPEN）注文のみ抽出
        return filter_open_orders(resp.orders)
