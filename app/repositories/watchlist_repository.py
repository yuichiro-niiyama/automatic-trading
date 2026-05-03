import uuid

from sqlalchemy.orm import Session

from app.models.watchlist_item import WatchlistItem


class WatchlistRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_all(self) -> list[WatchlistItem]:
        return self.db.query(WatchlistItem).order_by(WatchlistItem.symbol).all()

    def get_enabled(self) -> list[WatchlistItem]:
        return self.db.query(WatchlistItem).filter(WatchlistItem.enabled.is_(True)).order_by(WatchlistItem.symbol).all()

    def get_by_id(self, item_id: uuid.UUID) -> WatchlistItem | None:
        return self.db.query(WatchlistItem).filter(WatchlistItem.id == item_id).first()

    def get_by_symbol(self, symbol: str) -> WatchlistItem | None:
        return self.db.query(WatchlistItem).filter(WatchlistItem.symbol == symbol).first()

    def create(self, item: WatchlistItem) -> WatchlistItem:
        self.db.add(item)
        self.db.commit()
        self.db.refresh(item)
        return item

    def update(self, item: WatchlistItem) -> WatchlistItem:
        self.db.commit()
        self.db.refresh(item)
        return item

    def delete(self, item: WatchlistItem) -> None:
        self.db.delete(item)
        self.db.commit()
