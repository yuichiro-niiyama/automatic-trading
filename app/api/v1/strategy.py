"""戦略設定 API エンドポイント。"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.strategy_config import StrategyConfig
from app.schemas.strategy import StrategyConfigCreate, StrategyConfigResponse, StrategyConfigUpdate
from app.services.config.strategy import StrategyConfigService

router = APIRouter(prefix="/strategies")


@router.get(
    "/",
    response_model=list[StrategyConfigResponse],
    summary="戦略設定一覧を取得",
    description="登録されている全戦略設定を返します。",
)
def list_strategies(db: Session = Depends(get_db)) -> list[StrategyConfig]:
    """戦略設定一覧を取得する。"""
    return StrategyConfigService(db).list_all()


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
    return StrategyConfigService(db).create(body)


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
    config = StrategyConfigService(db).update(config_id, body)
    # 更新対象が存在しない場合は 404。
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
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
    if not StrategyConfigService(db).delete(config_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
