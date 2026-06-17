import uuid
from typing import Optional, ClassVar

from sqlalchemy.orm import Session

from app.models.base import Base


class BaseRepository:
    """全リポジトリの共通基底クラス。

    テーブル共通の CRUD 操作（get_all, get_by_id, create, update, delete）を提供する。
    継承先では `_model_class` に SQLAlchemy モデルクラスを設定する。

    Example:
        class WatchlistRepository(BaseRepository):
            _model_class: ClassVar[type] = WatchlistItem

            def get_by_symbol(self, symbol: str) -> Optional[WatchlistItem]:
                return self.db.query(WatchlistItem).filter(WatchlistItem.symbol == symbol).first()
    """

    _model_class: ClassVar[type]  # 継承先で束縛する

    def __init__(self, db: Session) -> None:
        """リポジトリを SQLAlchemy セッションで初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        self.db = db

    @property
    def _model(self) -> type:
        """継承先が設定したモデルクラスを返す。

        Returns:
            継承先で `_model_class` に束縛された SQLAlchemy モデルクラス。
        """
        return self._model_class

    def get_all(self) -> list:
        """全レコードを取得する。

        Returns:
            モデルオブジェクトのリスト。
        """
        # 継承先のモデルクラスで全件 SELECT
        return self.db.query(self._model).all()

    def get_by_id(self, id_: uuid.UUID) -> Optional[object]:
        """ID で1件取得する。

        Args:
            id_: 主キー ID。

        Returns:
            該当するモデルオブジェクト。存在しない場合は None。
        """
        # 主キーで1件検索（存在しなければ None）
        return self.db.query(self._model).filter(self._model.id == id_).first()

    def create(self, item):
        """レコードを新規作成する。

        Args:
            item: 作成するモデルオブジェクト。

        Returns:
            作成され DB に反映されたモデルオブジェクト。
        """
        self.db.add(item)
        self.db.commit()
        # commit 後の DB 生成値（id, created_at 等）を ORM に反映
        self.db.refresh(item)
        return item

    def update(self, item):
        """レコードを更新する。

        Args:
            item: 更新するモデルオブジェクト（属性は呼び出し元で変更済み）。

        Returns:
            更新され DB に反映されたモデルオブジェクト。
        """
        self.db.commit()
        self.db.refresh(item)
        return item

    def delete(self, item) -> None:
        """レコードを削除する。

        Args:
            item: 削除するモデルオブジェクト。
        """
        self.db.delete(item)
        self.db.commit()
