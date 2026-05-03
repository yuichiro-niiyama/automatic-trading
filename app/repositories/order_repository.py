from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.order import Order
from app.repositories.base import BaseRepository


class OrderRepository(BaseRepository):
    """Order テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = Order

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_all(self) -> list[Order]:
        """全注文を新しい順に取得する。"""
        return self.db.query(Order).order_by(Order.created_at.desc()).all()

    def get_pending_by_symbol(self, symbol: str, side: str) -> list[Order]:
        """指定銘柄・方向の未決済注文（PENDING）を取得する。

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY または SELL）。

        Returns:
            該当する未決済 Order のリスト。
        """
        return (
            self.db.query(Order)
            .filter(
                Order.symbol == symbol,
                Order.side == side,
                Order.status == "PENDING",
            )
            .all()
        )

    def get_open_orders(self) -> list[Order]:
        """全未決済注文を取得する。

        Returns:
            PENDING 状態の Order のリスト。
        """
        return self.db.query(Order).filter(Order.status == "PENDING").all()
