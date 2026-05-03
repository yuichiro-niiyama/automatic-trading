import uuid

from sqlalchemy.orm import Session

from app.models.order import Order


class OrderRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_all(self) -> list[Order]:
        return self.db.query(Order).order_by(Order.created_at.desc()).all()

    def get_by_id(self, order_id: uuid.UUID) -> Order | None:
        return self.db.query(Order).filter(Order.id == order_id).first()

    def get_pending_by_symbol(self, symbol: str, side: str) -> list[Order]:
        """指定銘柄・方向の未決済注文（PENDING）を取得。"""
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
        """全未決済注文を取得。"""
        return self.db.query(Order).filter(Order.status == "PENDING").all()

    def create(self, order: Order) -> Order:
        self.db.add(order)
        self.db.commit()
        self.db.refresh(order)
        return order

    def update(self, order: Order) -> Order:
        self.db.commit()
        self.db.refresh(order)
        return order
