"""戦略セットサービス。StrategySet と紐づく戦略・銘柄の CRUD を担当する。"""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.repositories.strategy_set_repository import (
    StrategySetRepository,
    StrategySetStrategyRepository,
    StrategySetSymbolRepository,
)
from app.schemas.strategy_set import (
    StrategySetCreate,
    StrategySetStrategyCreate,
    StrategySetStrategyUpdate,
    StrategySetSymbolCreate,
    StrategySetUpdate,
)
from app.services.trading.cycle_settings import invalidate_cycle_settings


class StrategySetNotFoundError(Exception):
    """戦略セットまたはセット内アイテムが存在しない場合に送出する。"""


class StrategySetService:
    """戦略セット（StrategySet）とセット内の戦略・監視銘柄を管理するサービス。"""

    def __init__(self, db: Session) -> None:
        """3 つのリポジトリを注入して初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        self.db = db
        self.set_repo = StrategySetRepository(db)
        self.strategy_repo = StrategySetStrategyRepository(db)
        self.symbol_repo = StrategySetSymbolRepository(db)

    def _invalidate_cache(self) -> None:
        """TradingLoop が読む有効戦略セットキャッシュを無効化する。

        セットの作成・更新・有効化・紐づけ変更のたびに呼ぶ。
        """
        invalidate_cycle_settings()

    @staticmethod
    def _set_summary(s: StrategySet, *, strategy_count: int = 0, symbol_count: int = 0) -> dict:
        """StrategySet ORM を一覧・更新 API レスポンス用 dict に変換する。

        Args:
            s: 変換元の StrategySet。
            strategy_count: セット内戦略数（一覧 API 用。詳細取得時は省略可）。
            symbol_count: セット内銘柄数（一覧 API 用）。

        Returns:
            StrategySetResponse 相当の dict。
        """
        return {
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "enabled": s.enabled,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
            "strategy_count": strategy_count,
            "symbol_count": symbol_count,
        }

    @staticmethod
    def _strategy_response(item: StrategySetStrategy) -> dict:
        """StrategySetStrategy を API レスポンス用 dict に変換する。

        strategy_config リレーションから表示名・種別を埋める（未ロード時は空文字）。

        Args:
            item: 変換元の StrategySetStrategy。

        Returns:
            StrategySetStrategyResponse 相当の dict。
        """
        cfg = item.strategy_config
        return {
            "id": item.id,
            "strategy_set_id": item.strategy_set_id,
            "strategy_config_id": item.strategy_config_id,
            "enabled": item.enabled,
            "strategy_name": cfg.name if cfg else "",
            "strategy_type": cfg.strategy_type if cfg else "",
        }

    @staticmethod
    def _symbol_response(item: StrategySetSymbol) -> dict:
        """StrategySetSymbol を API レスポンス用 dict に変換する。

        watchlist_item リレーションから symbol / name / market を埋める。

        Args:
            item: 変換元の StrategySetSymbol。

        Returns:
            StrategySetSymbolResponse 相当の dict。
        """
        w = item.watchlist_item
        return {
            "id": item.id,
            "strategy_set_id": item.strategy_set_id,
            "watchlist_item_id": item.watchlist_item_id,
            "enabled": item.enabled,
            "symbol": w.symbol if w else "",
            "name": w.name if w else "",
            "market": w.market if w else "US",
        }

    def list_all(self) -> list[dict]:
        """戦略セット一覧を返す（各セットの戦略数・銘柄数付き）。

        Returns:
            各セットのサマリ dict のリスト。
        """
        sets = self.set_repo.get_all()
        # リレーションから戦略数・銘柄数を集計
        return [
            self._set_summary(
                s,
                strategy_count=len(s.strategies) if s.strategies else 0,
                symbol_count=len(s.symbols) if s.symbols else 0,
            )
            for s in sets
        ]

    def create(self, body: StrategySetCreate) -> dict:
        """戦略セットを新規作成する。

        新規セットは常に ``enabled=False`` で作成し、``body.enabled`` が True のときのみ
        ``activate`` で他セットを無効化してから有効化する。

        Args:
            body: セット名・説明・作成直後の有効化フラグ。

        Returns:
            作成（および有効化）後のサマリ dict。
        """
        s = StrategySet(name=body.name, description=body.description, enabled=False)
        s = self.set_repo.create(s)

        if body.enabled:
            # 同時に有効なセットは 1 つのみ（リポジトリが他セットを無効化）
            s = self.set_repo.activate(s.id)

        self._invalidate_cache()
        return self._set_summary(s)

    def get_detail(self, set_id: uuid.UUID) -> Optional[dict]:
        """戦略セットの詳細（紐づく戦略・銘柄含む）を返す。

        Args:
            set_id: 対象セット ID。

        Returns:
            詳細 dict。存在しない場合 None。
        """
        s = self.set_repo.get_detail(set_id)
        if s is None:
            return None

        # セット本体 + 紐づく戦略・銘柄をレスポンス形式に展開
        return {
            **self._set_summary(s),
            "strategies": [self._strategy_response(it) for it in (s.strategies or [])],
            "symbols": [self._symbol_response(it) for it in (s.symbols or [])],
        }

    def update(self, set_id: uuid.UUID, body: StrategySetUpdate) -> Optional[dict]:
        """戦略セットを部分的に更新する。

        ``body.enabled`` が True のときは ``activate`` を呼び、他セットを無効化する。

        Args:
            set_id: 更新対象セット ID。
            body: 更新フィールド。

        Returns:
            更新後のサマリ dict。存在しない場合 None。
        """
        s = self.set_repo.get_by_id(set_id)
        if s is None:
            return None

        if body.name is not None:
            s.name = body.name
        if body.description is not None:
            s.description = body.description
        if body.enabled is not None:
            s.enabled = body.enabled

        s = self.set_repo.update(s)

        if body.enabled:
            s = self.set_repo.activate(set_id)

        self._invalidate_cache()
        return self._set_summary(s)

    def delete(self, set_id: uuid.UUID) -> bool:
        """戦略セットを削除する（紐づく戦略・銘柄は CASCADE）。

        Args:
            set_id: 削除対象セット ID。

        Returns:
            削除に成功した場合 True。存在しない場合 False。
        """
        s = self.set_repo.get_by_id(set_id)
        if s is None:
            return False

        self.set_repo.delete(s)
        self._invalidate_cache()
        return True

    def activate(self, set_id: uuid.UUID) -> dict:
        """戦略セットを有効化する（他セットはすべて無効化）。

        Args:
            set_id: 有効化するセット ID。

        Returns:
            有効化後のサマリ dict。

        Raises:
            StrategySetNotFoundError: セットが存在しない場合。
        """
        try:
            # 他セットを無効化してから対象セットを有効化
            s = self.set_repo.activate(set_id)
        except ValueError as exc:
            raise StrategySetNotFoundError() from exc

        self._invalidate_cache()
        return self._set_summary(s)

    def list_strategies(self, set_id: uuid.UUID) -> list[dict]:
        """セット内の戦略紐づけ一覧を返す。

        Args:
            set_id: 対象セット ID。

        Returns:
            StrategySetStrategy レスポンス dict のリスト。
        """
        items = self.strategy_repo.get_by_set(set_id)
        return [self._strategy_response(item) for item in items]

    def add_strategy(self, set_id: uuid.UUID, body: StrategySetStrategyCreate) -> dict:
        """セットに既存 StrategyConfig を紐づける。

        Args:
            set_id: 対象セット ID。
            body: 紐づける strategy_config_id。

        Returns:
            作成された StrategySetStrategy のレスポンス dict。

        Raises:
            StrategySetNotFoundError: セットが存在しない場合。
        """
        if self.set_repo.get_by_id(set_id) is None:
            raise StrategySetNotFoundError()

        item = StrategySetStrategy(strategy_set_id=set_id, strategy_config_id=body.strategy_config_id)
        item = self.strategy_repo.create(item)
        self._invalidate_cache()
        return self._strategy_response(item)

    def update_strategy(
        self,
        set_id: uuid.UUID,
        item_id: uuid.UUID,
        body: StrategySetStrategyUpdate,
    ) -> Optional[dict]:
        """セット内の戦略紐づけ（enabled フラグ）を更新する。

        item_id が set_id に属さない場合は None（API 層で 404）。

        Args:
            set_id: 対象セット ID。
            item_id: 更新対象 StrategySetStrategy ID。
            body: 更新フィールド。

        Returns:
            更新後のレスポンス dict。対象が存在しないかセット不一致の場合 None。
        """
        item = self.strategy_repo.get_by_id(item_id)
        if item is None or str(item.strategy_set_id) != str(set_id):
            return None

        if body.enabled is not None:
            item.enabled = body.enabled

        item = self.strategy_repo.update(item)
        self._invalidate_cache()
        return self._strategy_response(item)

    def remove_strategy(self, set_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        """セットから戦略の紐づけを外す。

        Args:
            set_id: 対象セット ID。
            item_id: 削除対象 StrategySetStrategy ID。

        Returns:
            削除に成功した場合 True。対象が存在しないかセット不一致の場合 False。
        """
        item = self.strategy_repo.get_by_id(item_id)
        if item is None or str(item.strategy_set_id) != str(set_id):
            return False

        self.strategy_repo.delete(item)
        self._invalidate_cache()
        return True

    def list_symbols(self, set_id: uuid.UUID) -> list[dict]:
        """セット内の監視銘柄紐づけ一覧を返す。

        Args:
            set_id: 対象セット ID。

        Returns:
            StrategySetSymbol レスポンス dict のリスト。
        """
        items = self.symbol_repo.get_by_set(set_id)
        return [self._symbol_response(item) for item in items]

    def add_symbol(self, set_id: uuid.UUID, body: StrategySetSymbolCreate) -> dict:
        """セットに既存 WatchlistItem を紐づける。

        Args:
            set_id: 対象セット ID。
            body: 紐づける watchlist_item_id。

        Returns:
            作成された StrategySetSymbol のレスポンス dict。

        Raises:
            StrategySetNotFoundError: セットが存在しない場合。
        """
        if self.set_repo.get_by_id(set_id) is None:
            raise StrategySetNotFoundError()

        item = StrategySetSymbol(strategy_set_id=set_id, watchlist_item_id=body.watchlist_item_id)
        item = self.symbol_repo.create(item)
        self._invalidate_cache()
        # watchlist_item リレーションを _symbol_response で読むため DB から再読込
        self.db.refresh(item)
        return self._symbol_response(item)

    def remove_symbol(self, set_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        """セットから監視銘柄の紐づけを外す。

        Args:
            set_id: 対象セット ID。
            item_id: 削除対象 StrategySetSymbol ID。

        Returns:
            削除に成功した場合 True。対象が存在しないかセット不一致の場合 False。
        """
        item = self.symbol_repo.get_by_id(item_id)
        if item is None or str(item.strategy_set_id) != str(set_id):
            return False

        self.symbol_repo.delete(item)
        self._invalidate_cache()
        return True
