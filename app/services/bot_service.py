"""Bot 制御サービス。モード切り替えと状態取得を担当する。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.risk_state_repository import RiskStateRepository
from app.schemas.bot import (
    BotModeUpdateRequest,
    BotModeUpdateResponse,
    BotSettingsUpdateRequest,
    BotSettingsUpdateResponse,
    BotStatusResponse,
)
from app.services.audit_service import AuditService
from app.services.cache_service import setting_cache


@dataclass
class BotService:
    """Bot の制御（モード切替、状態取得）を担当するサービス。"""

    db: Session
    settings: Settings

    def __post_init__(self) -> None:
        """dataclass 初期化後にリポジトリとサービスを注入する。"""
        self.bot_setting_repo = BotSettingRepository(self.db)
        self.risk_state_repo = RiskStateRepository(self.db)
        self.audit = AuditService(self.db)
        self._trading_mode: str | None = None

    def get_status(self) -> BotStatusResponse:
        """Bot の現在状態を集約して返す。

        Returns:
            BotStatusResponse。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        risk_state = self.risk_state_repo.get_current()
        daily_pl = self._compute_daily_realized_pl()

        return BotStatusResponse(
            trading_mode=bot_setting.trading_mode,
            security_firm=bot_setting.security_firm,
            market=bot_setting.market,
            currency=bot_setting.currency,
            emergency_stop_active=risk_state.emergency_stop_active,
            emergency_stop_reason=risk_state.emergency_stop_reason,
            daily_realized_pl=daily_pl,
            max_daily_loss=bot_setting.max_daily_loss,
            stop_loss_pct=bot_setting.stop_loss_pct,
            take_profit_pct=bot_setting.take_profit_pct,
            stop_loss_pct_short=bot_setting.stop_loss_pct_short,
            take_profit_pct_short=bot_setting.take_profit_pct_short,
            max_positions=bot_setting.max_positions,
            max_capital_per_symbol_pct=bot_setting.max_capital_per_symbol_pct,
            bot_enabled=bot_setting.enabled,
            long_enabled=bot_setting.long_enabled,
            short_enabled=bot_setting.short_enabled,
            auto_start_enabled=bot_setting.auto_start_enabled,
            auto_start_time=bot_setting.auto_start_time,
            auto_end_time=bot_setting.auto_end_time,
            auto_close_before_end=bot_setting.auto_close_before_end,
            auto_close_minutes=bot_setting.auto_close_minutes,
        )

    def update_mode(self, request: BotModeUpdateRequest) -> BotModeUpdateResponse:
        """取引モードを切り替える。

        - live → paper: 即時切替
        - paper → live: confirmed=true 必須、緊急停止中は不可

        Args:
            request: 切替リクエスト。

        Returns:
            BotModeUpdateResponse。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        risk_state = self.risk_state_repo.get_current()
        previous_mode = bot_setting.trading_mode

        # live → paper: 常に許可
        if request.trading_mode == "paper" and previous_mode == "live":
            bot_setting.trading_mode = "paper"
            self.bot_setting_repo.update(bot_setting)
            self.audit.log("MODE_CHANGE", "bot_setting", str(bot_setting.id), {
                "previous_mode": previous_mode, "new_mode": "paper",
            })
            return BotModeUpdateResponse(
                previous_mode=previous_mode,
                current_mode="paper",
                message="Trading mode changed to paper.",
            )

        # paper → live: 確認必須
        if request.trading_mode == "live" and previous_mode == "paper":
            if risk_state.emergency_stop_active:
                return BotModeUpdateResponse(
                    previous_mode=previous_mode,
                    current_mode=previous_mode,
                    message="Cannot switch to live while emergency stop is active.",
                    requires_confirmation=False,
                )

            if not request.confirmed:
                return BotModeUpdateResponse(
                    previous_mode=previous_mode,
                    current_mode=previous_mode,
                    message="Switching to live mode requires confirmation. Set confirmed=true to proceed.",
                    requires_confirmation=True,
                )

            bot_setting.trading_mode = "live"
            self.bot_setting_repo.update(bot_setting)
            self.audit.log("MODE_CHANGE", "bot_setting", str(bot_setting.id), {
                "previous_mode": previous_mode, "new_mode": "live",
            })
            return BotModeUpdateResponse(
                previous_mode=previous_mode,
                current_mode="live",
                message="Trading mode changed to live. Real orders will be sent to the broker.",
            )

        # 同じモードへの切り替え
        if request.trading_mode == previous_mode:
            return BotModeUpdateResponse(
                previous_mode=previous_mode,
                current_mode=previous_mode,
                message=f"Already in {previous_mode} mode.",
            )

        return BotModeUpdateResponse(
            previous_mode=previous_mode,
            current_mode=previous_mode,
            message=f"Unknown mode transition: {previous_mode} → {request.trading_mode}.",
        )

    def update_settings(self, request: BotSettingsUpdateRequest) -> BotSettingsUpdateResponse:
        """Bot のリスク設定・自動運転フラグを更新する。

        指定されたフィールドのみを部分更新し、更新後の設定を返す。

        Args:
            request: 更新リクエスト（全フィールド省略可）。

        Returns:
            BotSettingsUpdateResponse。
        """
        bot_setting = self.bot_setting_repo.get_latest()

        if request.max_daily_loss is not None:
            bot_setting.max_daily_loss = request.max_daily_loss
        if request.stop_loss_pct is not None:
            bot_setting.stop_loss_pct = request.stop_loss_pct
        if request.take_profit_pct is not None:
            bot_setting.take_profit_pct = request.take_profit_pct
        if request.max_positions is not None:
            bot_setting.max_positions = request.max_positions
        if request.max_capital_per_symbol_pct is not None:
            bot_setting.max_capital_per_symbol_pct = request.max_capital_per_symbol_pct
        if request.enabled is not None:
            bot_setting.enabled = request.enabled
        if request.long_enabled is not None:
            bot_setting.long_enabled = request.long_enabled
        if request.short_enabled is not None:
            bot_setting.short_enabled = request.short_enabled
        if request.auto_start_enabled is not None:
            bot_setting.auto_start_enabled = request.auto_start_enabled
        if request.auto_start_time is not None:
            bot_setting.auto_start_time = request.auto_start_time or None
        if request.auto_end_time is not None:
            bot_setting.auto_end_time = request.auto_end_time or None
        if request.auto_close_before_end is not None:
            bot_setting.auto_close_before_end = request.auto_close_before_end
        if request.auto_close_minutes is not None:
            bot_setting.auto_close_minutes = request.auto_close_minutes
        if request.stop_loss_pct_short is not None:
            bot_setting.stop_loss_pct_short = request.stop_loss_pct_short
        if request.take_profit_pct_short is not None:
            bot_setting.take_profit_pct_short = request.take_profit_pct_short
        if request.security_firm is not None:
            bot_setting.security_firm = request.security_firm
        if request.market is not None:
            bot_setting.market = request.market
        if request.currency is not None:
            bot_setting.currency = request.currency

        self.bot_setting_repo.update(bot_setting)
        setting_cache.invalidate("bot_setting")
        self.audit.log("SETTINGS_UPDATED", "bot_setting", str(bot_setting.id), {
            "max_daily_loss": str(bot_setting.max_daily_loss),
            "stop_loss_pct": str(bot_setting.stop_loss_pct),
            "take_profit_pct": str(bot_setting.take_profit_pct),
            "stop_loss_pct_short": str(bot_setting.stop_loss_pct_short),
            "take_profit_pct_short": str(bot_setting.take_profit_pct_short),
            "max_positions": bot_setting.max_positions,
            "max_capital_per_symbol_pct": str(bot_setting.max_capital_per_symbol_pct),
            "enabled": bot_setting.enabled,
            "auto_start_enabled": bot_setting.auto_start_enabled,
        })

        return BotSettingsUpdateResponse(
            message="Settings updated.",
            max_daily_loss=bot_setting.max_daily_loss,
            stop_loss_pct=bot_setting.stop_loss_pct,
            take_profit_pct=bot_setting.take_profit_pct,
            stop_loss_pct_short=bot_setting.stop_loss_pct_short,
            take_profit_pct_short=bot_setting.take_profit_pct_short,
            max_positions=bot_setting.max_positions,
            max_capital_per_symbol_pct=bot_setting.max_capital_per_symbol_pct,
            enabled=bot_setting.enabled,
            long_enabled=bot_setting.long_enabled,
            short_enabled=bot_setting.short_enabled,
            auto_start_enabled=bot_setting.auto_start_enabled,
            auto_start_time=bot_setting.auto_start_time,
            auto_end_time=bot_setting.auto_end_time,
            auto_close_before_end=bot_setting.auto_close_before_end,
            auto_close_minutes=bot_setting.auto_close_minutes,
            base_capital=bot_setting.base_capital,
            security_firm=bot_setting.security_firm,
            market=bot_setting.market,
            currency=bot_setting.currency,
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    # 米国市場の取引日: プレマーケット開始(4:00 ET) を区切りとする

    @classmethod
    def _et_offset_hours(cls) -> int:
        """米国東部時間のUTCオフセット時間を返す（EDT=4, EST=5）。"""
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        return int(et.utcoffset().total_seconds() // 3600)

    @classmethod
    def _market_day_start(cls) -> datetime:
        """直近の取引日開始（ET 4:00）をUTCで返す。"""
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        offset = cls._et_offset_hours()
        today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
        if et < today_start_et:
            today_start_et -= timedelta(days=1)
        return (today_start_et + timedelta(hours=offset)).replace(tzinfo=timezone.utc)

    def _compute_daily_realized_pl(self) -> Decimal:
        """本取引日に約定した売り注文から実現損益を概算する。取引日は ET 4:00 区切り。

        Returns:
            本取引日の実現損益（概算）。
        """
        if self._trading_mode is None:
            self._trading_mode = self.bot_setting_repo.get_latest().trading_mode
        today_start = self._market_day_start()
        filled_orders = self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= today_start,
            Order.side == "SELL",
            Order.trading_mode == self._trading_mode,
        ).all()

        pl = Decimal("0")
        for o in filled_orders:
            if o.filled_price is not None and o.price is not None and o.price > 0:
                pl += (o.filled_price - o.price) * o.filled_qty
        return pl
