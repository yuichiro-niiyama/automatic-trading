"""監視銘柄サービス。ウォッチリストの登録・一覧・削除を担当する。"""

import uuid

from sqlalchemy.orm import Session

from app.models.watchlist_item import WatchlistItem
from app.repositories.watchlist_repository import WatchlistRepository
from app.schemas.watchlist import WatchlistItemCreate
from app.infrastructure.cache import setting_cache


class WatchlistDuplicateSymbolError(Exception):
    """同一シンボルが既にウォッチリストに登録されている場合に送出する。"""

    def __init__(self, symbol: str) -> None:
        """Args:
            symbol: 重複した銘柄コード。

        Raises:
            親クラスへメッセージ ``Symbol already exists: {symbol}`` を渡す。
        """
        self.symbol = symbol
        super().__init__(f"Symbol already exists: {symbol}")


class WatchlistService:
    """監視銘柄（ウォッチリスト）の CRUD を担当するサービス。"""

    def __init__(self, db: Session) -> None:
        """リポジトリを注入して初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        self.db = db
        self.repo = WatchlistRepository(db)

    def list_all(self) -> list[WatchlistItem]:
        """登録済みの監視銘柄をすべて返す。

        Returns:
            WatchlistItem のリスト（登録順はリポジトリ実装に従う）。
        """
        # 全件取得（ページングなし）
        return self.repo.get_all()

    def create(self, body: WatchlistItemCreate) -> WatchlistItem:
        """監視銘柄を新規登録する。

        登録成功後は取引ループが参照する ``watchlist_all`` キャッシュを無効化する。

        Args:
            body: 登録する銘柄コード・名称・市場。

        Returns:
            永続化済みの WatchlistItem。

        Raises:
            WatchlistDuplicateSymbolError: 同一シンボルが既に存在する場合。
        """
        # DB 上のユニーク制約と整合させるため、事前にシンボル重複を確認する
        if self.repo.get_by_symbol(body.symbol):
            raise WatchlistDuplicateSymbolError(body.symbol)

        # リクエスト内容から ORM エンティティを組み立てて INSERT
        item = WatchlistItem(symbol=body.symbol, name=body.name, market=body.market)
        item = self.repo.create(item)

        # TradingLoop / SignalService が次サイクルで最新一覧を読むようキャッシュを落とす
        setting_cache.invalidate("watchlist_all")
        return item

    def delete(self, item_id: uuid.UUID) -> bool:
        """指定 ID の監視銘柄を削除する。

        削除成功時のみキャッシュを無効化する。存在しない ID はエラーにせず False を返す
        （API 層で 404 に変換する）。

        Args:
            item_id: 削除対象の WatchlistItem ID。

        Returns:
            削除に成功した場合 True。対象が存在しない場合 False。
        """
        item = self.repo.get_by_id(item_id)
        if item is None:
            return False

        # 物理削除後にウォッチリストキャッシュを無効化
        self.repo.delete(item)
        setting_cache.invalidate("watchlist_all")
        return True
