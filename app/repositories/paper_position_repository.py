from decimal import Decimal
from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.paper_position import PaperPosition
from app.repositories.base import BaseRepository


class PaperPositionRepository(BaseRepository):
    """PaperPosition テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = PaperPosition

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_all(self) -> list[PaperPosition]:
        """保有数量が非ゼロのポジションを全取得する。"""
        return self.db.query(PaperPosition).filter(PaperPosition.qty != 0).order_by(PaperPosition.symbol).all()

    def get_by_symbol(self, symbol: str) -> PaperPosition | None:
        """指定銘柄のポジションを取得する。

        Args:
            symbol: 銘柄コード。

        Returns:
            該当する PaperPosition、存在しない場合は None。
        """
        return self.db.query(PaperPosition).filter(PaperPosition.symbol == symbol).first()

    def upsert(self, symbol: str, filled_qty: int, filled_price: Decimal) -> PaperPosition:
        """約定数量・価格でポジションを更新（存在しなければ新規作成）する。

        平均取得単価は移動平均で再計算される。

        Args:
            symbol: 銘柄コード。
            filled_qty: 約定数量（買いは正、売りは負）。
            filled_price: 約定価格。

        Returns:
            更新または作成された PaperPosition。
        """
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
        """既存ポジションを保存する。

        Args:
            pos: 更新する PaperPosition オブジェクト。

        Returns:
            更新され DB に反映された PaperPosition。
        """
        self.db.commit()
        self.db.refresh(pos)
        return pos
