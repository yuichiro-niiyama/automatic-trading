"""DailyPnl テーブルのデータアクセスを担当するリポジトリ。"""

from datetime import date
from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.daily_pnl import DailyPnl
from app.repositories.base import BaseRepository


class DailyPnlRepository(BaseRepository):
    """DailyPnl の CRUD を担当するリポジトリ。trading_mode 別に集計する。"""

    _model_class: ClassVar[type] = DailyPnl

    def __init__(self, db: Session, trading_mode: str = "paper") -> None:
        super().__init__(db)
        self.trading_mode = trading_mode

    def get_by_date(self, target_date: date) -> DailyPnl | None:
        """指定日・現在 trading_mode の DailyPnl を取得する。"""
        return (
            self.db.query(DailyPnl)
            .filter(DailyPnl.date == target_date, DailyPnl.trading_mode == self.trading_mode)
            .first()
        )

    def get_all(self) -> list[DailyPnl]:
        """全期間の DailyPnl を日付降順で取得する（trading_mode でフィルタ）。"""
        return (
            self.db.query(DailyPnl)
            .filter(DailyPnl.trading_mode == self.trading_mode)
            .order_by(DailyPnl.date.desc())
            .all()
        )

    def get_latest_before_date(self, target_date: date) -> DailyPnl | None:
        """指定日より前で最新の DailyPnl を取得する。"""
        return (
            self.db.query(DailyPnl)
            .filter(
                DailyPnl.date < target_date,
                DailyPnl.trading_mode == self.trading_mode,
            )
            .order_by(DailyPnl.date.desc())
            .first()
        )

    def get_latest_with_assets_before_date(self, target_date: date) -> DailyPnl | None:
        """指定日より前で、資産総額が入っている最新の DailyPnl を取得する。"""
        return (
            self.db.query(DailyPnl)
            .filter(
                DailyPnl.date < target_date,
                DailyPnl.trading_mode == self.trading_mode,
                DailyPnl.total_assets.is_not(None),
            )
            .order_by(DailyPnl.date.desc())
            .first()
        )

    def upsert(self, pnl: DailyPnl) -> DailyPnl:
        """指定日・trading_mode の DailyPnl を更新または新規作成する。"""
        existing = self.get_by_date(pnl.date)
        if existing:
            existing.realized_pl = pnl.realized_pl
            existing.unrealized_pl = pnl.unrealized_pl
            existing.total_pl = pnl.total_pl
            if pnl.total_assets is not None:
                existing.total_assets = pnl.total_assets
            existing.total_trades = pnl.total_trades
            existing.winning_trades = pnl.winning_trades
            self.db.commit()
            self.db.refresh(existing)
            return existing
        pnl.trading_mode = self.trading_mode
        self.db.add(pnl)
        self.db.commit()
        self.db.refresh(pnl)
        return pnl
