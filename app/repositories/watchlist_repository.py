from typing import Optional, ClassVar

from sqlalchemy.orm import Session

from app.models.watchlist_item import WatchlistItem
from app.repositories.base import BaseRepository


class WatchlistRepository(BaseRepository):
    """WatchlistItem テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = WatchlistItem

    def __init__(self, db: Session) -> None:
        """Watchlist リポジトリを初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        super().__init__(db)

    def get_all(self) -> list[WatchlistItem]:
        """全監視銘柄をシンボル順に取得する。

        Returns:
            symbol 昇順の WatchlistItem リスト。
        """
        # symbol 昇順で全監視銘柄を取得
        return self.db.query(WatchlistItem).order_by(WatchlistItem.symbol).all()

    def get_by_symbol(self, symbol: str) -> Optional[WatchlistItem]:
        """指定シンボルの監視銘柄を取得する。

        Args:
            symbol: 銘柄コード。

        Returns:
            該当する WatchlistItem。存在しない場合は None。
        """
        # symbol 完全一致で1件検索
        return self.db.query(WatchlistItem).filter(WatchlistItem.symbol == symbol).first()
