import uuid
from typing import Optional, ClassVar

from sqlalchemy.orm import Session, joinedload

from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.repositories.base import BaseRepository


class StrategySetRepository(BaseRepository):
    """StrategySet のデータアクセス。"""

    _model_class: ClassVar[type] = StrategySet

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_all(self) -> list[StrategySet]:
        """全セットを戦略数・銘柄数付きで取得。"""
        return (
            self.db.query(StrategySet)
            .options(joinedload(StrategySet.strategies), joinedload(StrategySet.symbols))
            .order_by(StrategySet.created_at.desc())
            .all()
        )

    def get_active(self) -> Optional[StrategySet]:
        """有効なセットを取得（戦略・銘柄をEager Load）。

        Returns:
            有効な StrategySet。なければ None。
        """
        return (
            self.db.query(StrategySet)
            .filter(StrategySet.enabled.is_(True))
            .options(
                joinedload(StrategySet.strategies).joinedload(StrategySetStrategy.strategy_config),
                joinedload(StrategySet.symbols).joinedload(StrategySetSymbol.watchlist_item),
            )
            .first()
        )

    def activate(self, set_id: uuid.UUID) -> StrategySet:
        """指定セットを有効化し、他をすべて無効化。

        Args:
            set_id: 有効化するセットのID。

        Returns:
            有効化された StrategySet。

        Raises:
            ValueError: 指定IDのセットが存在しない場合。
        """
        self.db.query(StrategySet).update({"enabled": False})
        target = self.get_by_id(set_id)
        if target is None:
            raise ValueError(f"StrategySet {set_id} not found")
        target.enabled = True
        self.update(target)
        return target

    def get_detail(self, set_id: uuid.UUID) -> Optional[StrategySet]:
        """戦略・銘柄を含むセット詳細を取得。"""
        return (
            self.db.query(StrategySet)
            .filter(StrategySet.id == set_id)
            .options(
                joinedload(StrategySet.strategies).joinedload(StrategySetStrategy.strategy_config),
                joinedload(StrategySet.symbols).joinedload(StrategySetSymbol.watchlist_item),
            )
            .first()
        )


class StrategySetStrategyRepository(BaseRepository):
    """StrategySetStrategy のデータアクセス。"""

    _model_class: ClassVar[type] = StrategySetStrategy

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_by_set(self, set_id: uuid.UUID) -> list[StrategySetStrategy]:
        """セットに紐づく全戦略を StrategyConfig 込みで取得。"""
        return (
            self.db.query(StrategySetStrategy)
            .filter(StrategySetStrategy.strategy_set_id == set_id)
            .options(joinedload(StrategySetStrategy.strategy_config))
            .all()
        )


class StrategySetSymbolRepository(BaseRepository):
    """StrategySetSymbol のデータアクセス。"""

    _model_class: ClassVar[type] = StrategySetSymbol

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_by_set(self, set_id: uuid.UUID) -> list[StrategySetSymbol]:
        """セットに紐づく全銘柄を WatchlistItem 込みで取得。"""
        return (
            self.db.query(StrategySetSymbol)
            .filter(StrategySetSymbol.strategy_set_id == set_id)
            .options(joinedload(StrategySetSymbol.watchlist_item))
            .order_by(StrategySetSymbol.id)
            .all()
        )
