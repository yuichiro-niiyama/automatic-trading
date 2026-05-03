import uuid

from sqlalchemy.orm import Session

from app.models.strategy_config import StrategyConfig


class StrategyConfigRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_all(self) -> list[StrategyConfig]:
        return self.db.query(StrategyConfig).order_by(StrategyConfig.name).all()

    def get_enabled(self) -> list[StrategyConfig]:
        return self.db.query(StrategyConfig).filter(StrategyConfig.enabled.is_(True)).order_by(StrategyConfig.name).all()

    def get_by_id(self, config_id: uuid.UUID) -> StrategyConfig | None:
        return self.db.query(StrategyConfig).filter(StrategyConfig.id == config_id).first()

    def get_by_type(self, strategy_type: str) -> list[StrategyConfig]:
        return self.db.query(StrategyConfig).filter(StrategyConfig.strategy_type == strategy_type).all()

    def create(self, config: StrategyConfig) -> StrategyConfig:
        self.db.add(config)
        self.db.commit()
        self.db.refresh(config)
        return config

    def update(self, config: StrategyConfig) -> StrategyConfig:
        self.db.commit()
        self.db.refresh(config)
        return config

    def delete(self, config: StrategyConfig) -> None:
        self.db.delete(config)
        self.db.commit()
