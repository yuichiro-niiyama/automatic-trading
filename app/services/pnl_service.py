"""日次損益集計サービス。実現損益＋含み損益の計算と日次サマリを担当する。"""

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.daily_pnl import DailyPnl
from app.models.order import Order
from app.models.paper_position import PaperPosition
from app.repositories.daily_pnl_repository import DailyPnlRepository
from app.schemas.pnl import DailyPnlResponse
from app.services.broker_service import BrokerService


class PnlService:
    """日次損益の集計・取得を担当するサービス。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.repo = DailyPnlRepository(db)

    def compute_today(self) -> DailyPnlResponse:
        """本日の実現損益＋含み損益を計算して返す。DailyPnl テーブルにも反映する。

        Returns:
            DailyPnlResponse。
        """
        today = date.today()
        realized = self._compute_realized_pl()
        unrealized = self._compute_unrealized_pl()
        total = realized + unrealized

        pnl = DailyPnl(
            date=today,
            realized_pl=realized,
            unrealized_pl=unrealized,
            total_pl=total,
        )
        self.repo.upsert(pnl)

        return DailyPnlResponse(
            date=today,
            realized_pl=realized,
            unrealized_pl=unrealized,
            total_pl=total,
        )

    def get_today(self) -> DailyPnlResponse:
        """本日の DailyPnl を取得する。存在しなければ未計算のまま返す。

        Returns:
            DailyPnlResponse。
        """
        today = date.today()
        record = self.repo.get_by_date(today)
        if record is None:
            return self.compute_today()
        return DailyPnlResponse(
            date=record.date,
            realized_pl=record.realized_pl,
            unrealized_pl=record.unrealized_pl,
            total_pl=record.total_pl,
        )

    def get_history(self, days: int = 30) -> list[DailyPnlResponse]:
        """直近 n 日分の DailyPnl 履歴を返す。

        Args:
            days: 取得する日数。

        Returns:
            DailyPnlResponse のリスト（日付降順）。
        """
        records = self.repo.get_all()[:days]
        return [
            DailyPnlResponse(
                date=r.date,
                realized_pl=r.realized_pl,
                unrealized_pl=r.unrealized_pl,
                total_pl=r.total_pl,
            )
            for r in records
        ]

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _compute_realized_pl(self) -> Decimal:
        """本日約定した売り注文から実現損益を計算する。"""
        today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        filled = self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= today_start,
            Order.side == "SELL",
        ).all()

        pl = Decimal("0")
        for o in filled:
            if o.filled_price is not None and o.price is not None:
                pl += (o.filled_price - o.price) * o.filled_qty
        return pl

    def _compute_unrealized_pl(self) -> Decimal:
        """保有ポジションから含み損益を計算する（現在価格ベース）。"""
        positions = self.db.query(PaperPosition).filter(PaperPosition.qty > 0).all()
        if not positions:
            return Decimal("0")

        symbols = [p.symbol for p in positions]
        snapshot = BrokerService(self.settings).get_market_snapshot(symbols)
        price_map: dict[str, float] = {}
        if snapshot.status == "ok":
            for row in snapshot.rows:
                price_map[str(row.get("symbol", ""))] = float(row.get("last_price", 0) or 0)

        pl = Decimal("0")
        for pos in positions:
            current = Decimal(str(price_map.get(pos.symbol, 0)))
            if current > 0:
                pl += (current - pos.avg_cost_price) * pos.qty
        return pl
