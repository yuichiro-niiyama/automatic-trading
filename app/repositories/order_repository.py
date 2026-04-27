from sqlalchemy.orm import Session

from app.models.order import Order


class OrderRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_all(self) -> list[Order]:
        return self.db.query(Order).all()
