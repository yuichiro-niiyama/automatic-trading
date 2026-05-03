"""DailyPnl テーブルのデータアクセスを担当するリポジトリ。"""

from datetime import date
from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.daily_pnl import DailyPnl
from app.repositories.base import BaseRepository


class DailyPnlRepository(BaseRepository):
    """DailyPnl の CRUD を担当するリポジトリ。"""

    _model_class: ClassVar[type] = DailyPnl

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_by_date(self, target_date: date) -> DailyPnl | None:
        """指定日の DailyPnl を取得する。"""
        return self.db.query(DailyPnl).filter(DailyPnl.date == target_date).first()

    def get_all(self) -> list[DailyPnl]:
        """全期間の DailyPnl を日付降順で取得する。"""
        return self.db.query(DailyPnl).order_by(DailyPnl.date.desc()).all()

    def upsert(self, pnl: DailyPnl) -> DailyPnl:
        """指定日の DailyPnl を更新または新規作成する。"""
        existing = self.get_by_date(pnl.date)
        if existing:
            existing.realized_pl = pnl.realized_pl
            existing.unrealized_pl = pnl.unrealized_pl
            existing.total_pl = pnl.total_pl
            self.db.commit()
            self.db.refresh(existing)
            return existing
        self.db.add(pnl)
        self.db.commit()
        self.db.refresh(pnl)
        return pnl
