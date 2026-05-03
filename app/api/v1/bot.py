"""Bot 制御 API エンドポイント（モード切替、状態取得）。"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.bot import BotModeUpdateRequest, BotModeUpdateResponse, BotStatusResponse
from app.services.bot_service import BotService

router = APIRouter(prefix="/bot")


@router.get(
    "/status",
    response_model=BotStatusResponse,
    summary="Bot の状態を取得",
    description="現在の取引モード、緊急停止状態、日次損益、Bot 有効状態を返します。",
)
def get_bot_status(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BotStatusResponse:
    """Bot の現在状態を取得する。"""
    return BotService(db, settings).get_status()


@router.patch(
    "/mode",
    response_model=BotModeUpdateResponse,
    summary="取引モードを切り替え",
    description=(
        "取引モードを paper または live に切り替えます。"
        "paper→live への切り替え時は `confirmed: true` が必須です。"
        "緊急停止中は切り替えできません。"
    ),
)
def update_bot_mode(
    body: BotModeUpdateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BotModeUpdateResponse:
    """取引モードを切り替える。paper→live 時は確認フラグ必須。"""
    return BotService(db, settings).update_mode(body)
