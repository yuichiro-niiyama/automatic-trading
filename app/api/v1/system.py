"""システム設定 API エンドポイント（証券会社・市場・通貨などの接続設定）。"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.system import (
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    SystemSettingsUpdateResponse,
)
from app.services.config.system_settings import SystemSettingsModeUpdateError, SystemSettingsService

router = APIRouter(prefix="/system")


@router.get(
    "/settings",
    response_model=SystemSettingsResponse,
    summary="システム設定の取得",
    description="証券会社、取引市場、通貨、許可注文種別など現在のシステム設定を返します。",
)
def get_system_settings(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> SystemSettingsResponse:
    """システム設定を取得する。"""
    return SystemSettingsService(db, settings).get_settings()


@router.patch(
    "/settings",
    response_model=SystemSettingsUpdateResponse,
    summary="システム設定の更新",
    description="証券会社、取引市場、通貨、許可注文種別を更新します。指定された項目のみ部分更新されます。",
)
def update_system_settings(
    body: SystemSettingsUpdateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SystemSettingsUpdateResponse:
    """システム設定を更新する。"""
    try:
        return SystemSettingsService(db, settings).update_settings(body)
    except SystemSettingsModeUpdateError as exc:
        # 取引モード変更の制約違反は 400 で返す。
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)
