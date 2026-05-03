from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.paper_position import PaperPosition


class PaperPositionRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_all(self) -> list[PaperPosition]:
        return self.db.query(PaperPosition).filter(PaperPosition.qty != 0).order_by(PaperPosition.symbol).all()

    def get_by_symbol(self, symbol: str) -> PaperPosition | None:
        return self.db.query(PaperPosition).filter(PaperPosition.symbol == symbol).first()

    def upsert(self, symbol: str, filled_qty: int, filled_price: Decimal) -> PaperPosition:
        """約定時にポジションを更新。既存があれば平均取得単価を再計算、なければ新規作成。"""
        pos = self.get_by_symbol(symbol)
        if pos is None:
            pos = PaperPosition(
                symbol=symbol,
                qty=filled_qty,
                avg_cost_price=filled_price,
            )
            self.db.add(pos)
        else:
            total_cost = pos.avg_cost_price * pos.qty + filled_price * filled_qty
            pos.qty += filled_qty
            if pos.qty != 0:
                pos.avg_cost_price = total_cost / pos.qty
            else:
                pos.avg_cost_price = Decimal("0")
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def save(self, pos: PaperPosition) -> PaperPosition:
        self.db.commit()
        self.db.refresh(pos)
        return pos
