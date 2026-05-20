"""システム設定 API エンドポイント（証券会社・市場・通貨などの接続設定）。"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.bot import BotModeUpdateRequest
from app.schemas.system import (
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    SystemSettingsUpdateResponse,
)
from app.services.audit_service import AuditService
from app.services.bot_service import BotService

router = APIRouter(prefix="/system")


@router.get(
    "/settings",
    response_model=SystemSettingsResponse,
    summary="システム設定の取得",
    description="証券会社、取引市場、通貨、許可注文種別など現在のシステム設定を返します。",
)
def get_system_settings(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> SystemSettingsResponse:
    """システム設定を取得する。"""
    from app.factories.broker_factory import BrokerFactory

    setting = SystemSettingRepository(db).get_latest()
    profile = BrokerFactory.create_from_db(db, settings).profile
    return SystemSettingsResponse(
        trading_mode=setting.trading_mode,
        security_firm=profile.security_firm_str,
        market=profile.market_str,
        currency=profile.currency_str,
        allowed_order_types=",".join(profile.allowed_order_types),
    )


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
    repo = SystemSettingRepository(db)
    setting = repo.get_latest()
    audit = AuditService(db)

    if body.trading_mode is not None and body.trading_mode != setting.trading_mode:
        mode_result = BotService(db, settings).update_mode(
            BotModeUpdateRequest(trading_mode=body.trading_mode, confirmed=body.confirmed)
        )
        if mode_result.current_mode != body.trading_mode:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=mode_result.message)
        setting = repo.get_latest()

    if body.security_firm is not None:
        setting.security_firm = body.security_firm
    if body.market is not None:
        setting.market = body.market
    if body.currency is not None:
        setting.currency = body.currency
    if body.allowed_order_types is not None:
        setting.allowed_order_types = body.allowed_order_types

    repo.update(setting)
    from app.factories.broker_factory import BrokerFactory
    from app.services.cache_service import market_data_cache, setting_cache

    market_data_cache.invalidate_prefix("broker:")
    setting_cache.invalidate("system_setting")
    profile = BrokerFactory.create_from_db(db, settings).profile
    audit.log("SYSTEM_SETTINGS_UPDATED", "system_setting", str(setting.id), {
        "trading_mode": setting.trading_mode,
        "security_firm": profile.security_firm_str,
        "market": profile.market_str,
        "currency": profile.currency_str,
        "allowed_order_types": ",".join(profile.allowed_order_types),
    })

    return SystemSettingsUpdateResponse(
        message="System settings updated.",
        trading_mode=setting.trading_mode,
        security_firm=profile.security_firm_str,
        market=profile.market_str,
        currency=profile.currency_str,
        allowed_order_types=",".join(profile.allowed_order_types),
    )
