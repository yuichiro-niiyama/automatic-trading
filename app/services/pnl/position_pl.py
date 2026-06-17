"""moomoo ポジション・口座から含み損益・当日損益を取得する。

position_list_query / accinfo_query の値を正とし、ローカル DB の paper_positions は参照しない。
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.services.pnl.service import PnlService


class PnlPositionCalculator:
    """ブローカーポジション・口座スナップショットから損益を算出する。"""

    def __init__(self, service: PnlService) -> None:
        """Args:
            service: ブローカー生成に必要な PnlService 本体。
        """
        self._svc = service

    def fetch_account_snapshot(self) -> tuple[Optional[Decimal], Optional[Decimal], Optional[Decimal]]:
        """moomoo 口座情報から総資産・口座評価損益を取得する。

        Returns:
            (total_assets, account_growth, account_unrealized_pl) のタプル。
            account_growth は常に None（基準元本は廃止）。
            取得失敗時は (None, None, None)。
        """
        try:
            broker = self._svc._make_broker()
            account = broker.get_account_information()
            if account.status == "ok" and account.funds:
                funds = account.funds[0]
                raw = funds.get("total_assets")
                total_assets: Optional[Decimal] = None
                if raw is not None:
                    try:
                        total_assets = Decimal(str(raw))
                    except Exception:
                        total_assets = None
                # total_assets が無い口座は cash + market_val で代用
                if total_assets is None:
                    try:
                        cash = Decimal(str(funds.get("available_cash") or funds.get("cash") or 0))
                        market_val = Decimal(str(funds.get("market_val") or 0))
                        total_assets = cash + market_val
                    except Exception:
                        total_assets = None
                raw_unrealized = funds.get("unrealized_pl")
                try:
                    unrealized = Decimal(str(raw_unrealized)) if raw_unrealized is not None else None
                except Exception:
                    unrealized = None
                return total_assets, None, unrealized
        except Exception:
            # OpenD 未接続・タイムアウト等は呼び出し側で None 扱い
            pass
        return None, None, None

    def compute_unrealized_pl(self) -> Decimal:
        """moomoo のポジション一覧から含み損益を計算する（現在価格ベース）。

        Returns:
            全保有ポジション（qty != 0）の含み損益合計。取得失敗時は 0。
        """
        broker = self._svc._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return Decimal("0")

        pl = Decimal("0")
        for bp in broker_resp.positions:
            qty = int(bp.get("qty", 0) or 0)
            if qty == 0:
                # 当日決済済み行（qty=0）は含み損益に含めない
                continue
            raw_unrealized = bp.get("unrealized_pl")
            if raw_unrealized is not None:
                try:
                    pl += Decimal(str(raw_unrealized))
                    continue
                except Exception:
                    # ブローカー値が "--" など数値変換不可の場合は再計算へフォールバック
                    pass
            nominal = float(bp.get("nominal_price", 0) or 0)
            if nominal <= 0:
                continue
            cost = Decimal(str(bp.get("cost_price", 0) or 0))
            pl += (Decimal(str(nominal)) - cost) * qty
        return pl

    def compute_today_pl_breakdown_from_positions(
        self,
    ) -> Optional[tuple[Decimal, Decimal, Decimal]]:
        """moomoo positions の today_pl_val を qty 別に集計して返す。

        moomoo の position_list_query は当日関わったすべての銘柄を返す。
        - qty != 0: 保有中。today_pl_val = 当日の評価変動。
        - qty == 0: 当日建てて当日決済済み。today_pl_val = 当日の実現損益。

        Returns:
            (today_total, holdings_today_pl_val, closed_today_pl_val) の3タプル。
            positions が空・取得失敗時は None。
        """
        broker = self._svc._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return None

        today_total = Decimal("0")
        holdings_today = Decimal("0")
        closed_today = Decimal("0")
        for bp in broker_resp.positions:
            today_raw = bp.get("today_pl_val")
            if today_raw is None:
                continue
            try:
                v = Decimal(str(today_raw))
            except Exception:
                continue
            today_total += v
            try:
                qty = int(float(bp.get("qty", 0) or 0))
            except Exception:
                qty = 0
            if qty == 0:
                # 当日にフラットになった銘柄 → 実現損益側
                closed_today += v
            else:
                # まだ保有中 → 評価変動側
                holdings_today += v
        return today_total, holdings_today, closed_today

    def compute_today_total_from_positions(self) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """ポジション一覧から moomoo 日次損益合計と評価損益合計を返す。

        Returns:
            (today_pl_val 合計, pl_val 合計)。どちらも1件も取得できなければ None。
        """
        broker = self._svc._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return None, None

        today_total = Decimal("0")
        unrealized_total = Decimal("0")
        has_today = False
        has_unrealized = False
        for bp in broker_resp.positions:
            today_raw = bp.get("today_pl_val")
            if today_raw is not None:
                try:
                    today_total += Decimal(str(today_raw))
                    has_today = True
                except Exception:
                    pass

            pl_raw = bp.get("pl_val")
            if pl_raw is not None:
                try:
                    unrealized_total += Decimal(str(pl_raw))
                    has_unrealized = True
                    continue
                except Exception:
                    pass

        return (today_total if has_today else None, unrealized_total if has_unrealized else None)
