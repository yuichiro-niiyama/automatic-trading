from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.strategy_config import StrategyConfig
from app.repositories.base import BaseRepository


class StrategyConfigRepository(BaseRepository):
    """StrategyConfig テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = StrategyConfig

    def __init__(self, db: Session) -> None:
        """StrategyConfig リポジトリを初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        super().__init__(db)

    def get_all(self) -> list[StrategyConfig]:
        """全戦略設定を名前順に取得する。

        Returns:
            name 昇順の StrategyConfig リスト。
        """
        # name 昇順で全戦略設定を取得
        return self.db.query(StrategyConfig).order_by(StrategyConfig.name).all()

    def get_by_type(self, strategy_type: str) -> list[StrategyConfig]:
        """指定種別の戦略設定を取得する。

        Args:
            strategy_type: 戦略種別（例: sma_crossover）。

        Returns:
            該当する StrategyConfig のリスト。
        """
        # strategy_type で絞り込み
        return self.db.query(StrategyConfig).filter(StrategyConfig.strategy_type == strategy_type).all()
