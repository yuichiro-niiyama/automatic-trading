import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.strategy_config import StrategyConfig
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.schemas.strategy import StrategyConfigCreate, StrategyConfigResponse, StrategyConfigUpdate
from app.services.cache_service import setting_cache

router = APIRouter(prefix="/strategies")


@router.get(
    "/",
    response_model=list[StrategyConfigResponse],
    summary="戦略設定一覧を取得",
    description="登録されている全戦略設定を返します。",
)
def list_strategies(db: Session = Depends(get_db)) -> list[StrategyConfig]:
    """戦略設定一覧を取得する。"""
    return StrategyConfigRepository(db).get_all()


@router.post(
    "/",
    response_model=StrategyConfigResponse,
    status_code=status.HTTP_201_CREATED,
    summary="戦略設定を追加",
    description="新しい戦略設定を登録します。`parameters` は戦略種別に応じた JSON オブジェクトです。",
)
def create_strategy(
    body: StrategyConfigCreate,
    db: Session = Depends(get_db),
) -> StrategyConfig:
    """戦略設定を新規登録する。"""
    config = StrategyConfig(
        name=body.name,
        strategy_type=body.strategy_type,
        parameters=body.parameters,
        enabled=body.enabled,
    )
    config = StrategyConfigRepository(db).create(config)
    setting_cache.invalidate("strategies_sma")
    return config


@router.patch(
    "/{config_id}",
    response_model=StrategyConfigResponse,
    summary="戦略設定を更新",
    description="指定した戦略設定のパラメータ、名前、有効/無効を更新します。",
)
def update_strategy(
    config_id: uuid.UUID,
    body: StrategyConfigUpdate,
    db: Session = Depends(get_db),
) -> StrategyConfig:
    """戦略設定を部分的に更新する。"""
    repo = StrategyConfigRepository(db)
    config = repo.get_by_id(config_id)
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if body.name is not None:
        config.name = body.name
    if body.parameters is not None:
        config.parameters = body.parameters
    if body.enabled is not None:
        config.enabled = body.enabled
    config = repo.update(config)
    setting_cache.invalidate("strategies_sma")
    return config


@router.delete(
    "/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="戦略設定を削除",
    description="指定した戦略設定を削除します。",
)
def delete_strategy(
    config_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> None:
    """戦略設定を削除する。"""
    repo = StrategyConfigRepository(db)
    config = repo.get_by_id(config_id)
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    repo.delete(config)
    setting_cache.invalidate("strategies_sma")
