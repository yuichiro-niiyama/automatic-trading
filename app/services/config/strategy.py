"""戦略設定サービス。StrategyConfig の CRUD とキャッシュ無効化を担当する。"""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.models.strategy_config import StrategyConfig
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.schemas.strategy import StrategyConfigCreate, StrategyConfigUpdate
from app.infrastructure.cache import setting_cache


class StrategyConfigService:
    """戦略設定（StrategyConfig）の CRUD を担当するサービス。"""

    def __init__(self, db: Session) -> None:
        """リポジトリを注入して初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        self.db = db
        self.repo = StrategyConfigRepository(db)

    def list_all(self) -> list[StrategyConfig]:
        """登録済みの戦略設定をすべて返す。

        Returns:
            StrategyConfig のリスト。
        """
        # 全戦略設定を取得
        return self.repo.get_all()

    def create(self, body: StrategyConfigCreate) -> StrategyConfig:
        """戦略設定を新規登録する。

        ``parameters`` は戦略種別ごとの JSON（閾値・期間など）をそのまま保存する。

        Args:
            body: 戦略名・種別・パラメータ。

        Returns:
            永続化済みの StrategyConfig。
        """
        config = StrategyConfig(
            name=body.name,
            strategy_type=body.strategy_type,
            parameters=body.parameters,
        )
        config = self.repo.create(config)

        # 戦略マスタ一覧キャッシュを落とし、次回評価で新設定を読む
        setting_cache.invalidate("strategies_all")
        return config

    def update(self, config_id: uuid.UUID, body: StrategyConfigUpdate) -> Optional[StrategyConfig]:
        """戦略設定を部分的に更新する。

        body で None のフィールドは変更しない（PATCH セマンティクス）。

        Args:
            config_id: 更新対象の StrategyConfig ID。
            body: 更新フィールド。

        Returns:
            更新後の StrategyConfig。対象が存在しない場合 None。
        """
        config = self.repo.get_by_id(config_id)
        if config is None:
            return None

        # PATCH セマンティクス: None フィールドはスキップ
        if body.name is not None:
            config.name = body.name
        if body.parameters is not None:
            config.parameters = body.parameters

        config = self.repo.update(config)
        setting_cache.invalidate("strategies_all")
        return config

    def delete(self, config_id: uuid.UUID) -> bool:
        """戦略設定を削除する。

        Args:
            config_id: 削除対象の StrategyConfig ID。

        Returns:
            削除に成功した場合 True。対象が存在しない場合 False。
        """
        config = self.repo.get_by_id(config_id)
        if config is None:
            return False

        self.repo.delete(config)
        setting_cache.invalidate("strategies_all")
        return True
