"""Bot 制御 API エンドポイント（モード切替、状態取得、取引ループ起動/停止）。"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.bot import (
    BotModeUpdateRequest,
    BotModeUpdateResponse,
    BotSettingsUpdateRequest,
    BotSettingsUpdateResponse,
    BotStatusResponse,
)
from app.schemas.common import SimpleResult
from app.services.config.bot import BotService
from app.services.trading.loop import trading_loop

router = APIRouter(prefix="/bot")


@router.get(
    "/status",
    response_model=BotStatusResponse,
    summary="Bot の状態を取得",
    description="現在の取引モード、緊急停止状態、日次損益、Bot 有効状態、取引ループ実行状態を返します。",
)
def get_bot_status(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BotStatusResponse:
    """Bot の現在状態を取得する。"""
    status_data = BotService(db, settings).get_status()
    # インメモリの取引ループ状態を DB 状態にマージする。
    status_data.loop_running = trading_loop.is_running
    return status_data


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


@router.post(
    "/start",
    response_model=SimpleResult,
    summary="取引ループを開始",
    description="バックグラウンドの取引ループを開始します。監視銘柄のシグナル評価・注文・リスク管理が自動実行されます。",
)
async def start_trading_loop() -> SimpleResult:
    """取引ループを開始する。"""
    await trading_loop.start()
    return SimpleResult(ok=True, message="Trading loop started")


@router.patch(
    "/settings",
    response_model=BotSettingsUpdateResponse,
    summary="Bot 設定を更新",
    description="リスク上限や自動運転フラグなど Bot の設定を更新します。指定された項目のみ部分更新されます。",
)
def update_bot_settings(
    body: BotSettingsUpdateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BotSettingsUpdateResponse:
    """Bot 設定（リスク上限・自動運転フラグ）を更新する。"""
    return BotService(db, settings).update_settings(body)


@router.post(
    "/stop",
    response_model=SimpleResult,
    summary="取引ループを停止",
    description="バックグラウンドの取引ループを停止します。",
)
async def stop_trading_loop() -> SimpleResult:
    """取引ループを停止する。"""
    await trading_loop.stop()
    return SimpleResult(ok=True, message="Trading loop stopped")
