from typing import Optional, ClassVar

from sqlalchemy.orm import Session

from app.models.paper_position import PaperPosition
from app.repositories.base import BaseRepository


class PaperPositionRepository(BaseRepository):
    """paper_positions（auto_trade フラグ）のデータアクセス。"""

    _model_class: ClassVar[type] = PaperPosition

    def __init__(self, db: Session, trading_mode: str = "paper") -> None:
        super().__init__(db)
        self.trading_mode = trading_mode

    def get_all(self) -> list[PaperPosition]:
        """全フラグ行を取得する（trading_mode でフィルタ）。"""
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.trading_mode == self.trading_mode)
            .order_by(PaperPosition.symbol)
            .all()
        )

    def get_by_symbol(self, symbol: str) -> Optional[PaperPosition]:
        """指定銘柄のフラグ行を取得する。"""
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.symbol == symbol, PaperPosition.trading_mode == self.trading_mode)
            .first()
        )

    def ensure_symbol(self, symbol: str) -> PaperPosition:
        """銘柄フラグ行が無ければ作成する。"""
        pos = self.get_by_symbol(symbol)
        if pos is not None:
            return pos
        pos = PaperPosition(symbol=symbol, trading_mode=self.trading_mode, auto_trade_enabled=True)
        self.db.add(pos)
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def set_auto_trade_enabled(self, symbol: str, enabled: bool) -> PaperPosition:
        """指定銘柄の自動売買フラグを更新する。"""
        pos = self.get_by_symbol(symbol)
        if pos is None:
            pos = PaperPosition(
                symbol=symbol,
                trading_mode=self.trading_mode,
                auto_trade_enabled=enabled,
            )
            self.db.add(pos)
        else:
            pos.auto_trade_enabled = enabled
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def get_auto_trade_disabled_symbols(self) -> set[str]:
        """自動売買対象外の銘柄集合を返す。"""
        rows = (
            self.db.query(PaperPosition.symbol)
            .filter(
                PaperPosition.trading_mode == self.trading_mode,
                PaperPosition.auto_trade_enabled.is_(False),
            )
            .all()
        )
        return {str(r[0]) for r in rows}
