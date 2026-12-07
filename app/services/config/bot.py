"""Bot 制御サービス。モード切り替えと状態取得を担当する。"""

from typing import Optional

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.trading_constants import DEFAULT_SECURITY_FIRM_BY_MODE
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.bot import (
    BotModeUpdateRequest,
    BotModeUpdateResponse,
    BotSettingsUpdateRequest,
    BotSettingsUpdateResponse,
    BotStatusResponse,
)
from app.infrastructure.audit import AuditService
from app.infrastructure.cache import market_data_cache
from app.services.trading.cycle_settings import invalidate_cycle_settings
from app.services.broker.sdk_call_timeout import run_with_opend_timeout
from app.services.pnl.service import PnlService


@dataclass
class BotService:
    """Bot の制御（モード切替、状態取得）を担当するサービス。"""

    db: Session
    settings: Settings

    def __post_init__(self) -> None:
        """dataclass 初期化後にリポジトリとサービスを注入する。

        Returns:
            None（副作用としてインスタンス属性を設定）。
        """
        self.bot_setting_repo = BotSettingRepository(self.db)
        self.system_setting_repo = SystemSettingRepository(self.db)
        self.audit = AuditService(self.db)
        self._trading_mode: Optional[str] = None

    def get_status(self) -> BotStatusResponse:
        """Bot の現在状態を集約して返す。

        Returns:
            BotStatusResponse。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        system_setting = self.system_setting_repo.get_latest()
        # 本取引日の実現損益を moomoo 履歴から算出
        daily_pl = self._compute_daily_realized_pl()
        # TradingProfile 解決後の接続設定
        connection = self._resolved_connection_settings(system_setting)

        return BotStatusResponse(
            trading_mode=system_setting.trading_mode,
            security_firm=connection["security_firm"],
            market=connection["market"],
            currency=connection["currency"],
            emergency_stop_active=bot_setting.emergency_stop_active,
            emergency_stop_reason=bot_setting.emergency_stop_reason,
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
            base_capital=bot_setting.base_capital,
            entry_cooldown_after_stop_loss_min=bot_setting.entry_cooldown_after_stop_loss_min,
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
        system_setting = self.system_setting_repo.get_latest()
        bot_setting = self.bot_setting_repo.get_latest()
        previous_mode = system_setting.trading_mode

        # live → paper: 常に許可
        if request.trading_mode == "paper" and previous_mode == "live":
            system_setting.trading_mode = "paper"
            self._sync_connection_for_mode(system_setting, "paper")
            self.system_setting_repo.update(system_setting)
            self._invalidate_mode_caches()
            self.audit.log("MODE_CHANGE", "system_setting", str(system_setting.id), {
                "previous_mode": previous_mode, "new_mode": "paper",
            })
            return BotModeUpdateResponse(
                previous_mode=previous_mode,
                current_mode="paper",
                message="Trading mode changed to paper.",
            )

        # paper → live: 確認必須
        if request.trading_mode == "live" and previous_mode == "paper":
            if bot_setting.emergency_stop_active:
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

            system_setting.trading_mode = "live"
            self._sync_connection_for_mode(system_setting, "live")
            self.system_setting_repo.update(system_setting)
            self._invalidate_mode_caches()
            self.audit.log("MODE_CHANGE", "system_setting", str(system_setting.id), {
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

        # リクエストで指定されたフィールドのみ部分更新（PATCH セマンティクス）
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
        if request.base_capital is not None:
            bot_setting.base_capital = request.base_capital
        if request.entry_cooldown_after_stop_loss_min is not None:
            bot_setting.entry_cooldown_after_stop_loss_min = request.entry_cooldown_after_stop_loss_min
        self.bot_setting_repo.update(bot_setting)
        invalidate_cycle_settings()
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
            entry_cooldown_after_stop_loss_min=bot_setting.entry_cooldown_after_stop_loss_min,
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    # 米国市場の取引日: プレマーケット開始(4:00 ET) を区切りとする

    @classmethod
    def _et_offset_hours(cls) -> int:
        """米国東部時間のUTCオフセット時間を返す（EDT=4, EST=5）。

        Returns:
            UTC からのオフセット時間（時間単位）。
        """
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        return int(et.utcoffset().total_seconds() // 3600)

    @classmethod
    def _market_day_start(cls) -> datetime:
        """直近の取引日開始（ET 4:00）をUTCで返す。

        Returns:
            現在が属する取引セッションの開始時刻（UTC）。
        """
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        offset = cls._et_offset_hours()
        today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
        if et < today_start_et:
            today_start_et -= timedelta(days=1)
        return (today_start_et + timedelta(hours=offset)).replace(tzinfo=timezone.utc)

    def _compute_daily_realized_pl(self) -> Decimal:
        """本取引日の実現損益を moomoo 履歴から算出する。

        OpenD 未接続時はブロックせず 0 を返し、/bot/status を速やかに応答する。

        Returns:
            本取引日の実現損益合計。
        """
        try:
            return run_with_opend_timeout(
                lambda: PnlService(self.db, self.settings)._compute_realized_pl(),
                action="bot_daily_realized_pl",
            )
        except TimeoutError:
            return Decimal("0")

    @staticmethod
    def _sync_connection_for_mode(system_setting, trading_mode: str) -> None:
        """モード切替時に証券会社・通貨をモード別デフォルトへ揃える。

        paper で FUTUINC（米国シミュレーション）を使っていた場合、live へ切り替えても
        security_firm が残ると REAL 口座（多くは FUTUJP）に届かず資産が取れなくなる。
        """
        paper_firm = DEFAULT_SECURITY_FIRM_BY_MODE.get("paper", "FUTUINC").upper()
        live_firm = DEFAULT_SECURITY_FIRM_BY_MODE.get("live", "FUTUJP").upper()
        current_firm = str(getattr(system_setting, "security_firm", "") or "").strip().upper()

        if trading_mode == "live":
            # paper 用 FUTUINC が残っている場合は live 用証券会社へ切替
            if not current_firm or current_firm == paper_firm:
                system_setting.security_firm = live_firm
                system_setting.currency = "JPY" if live_firm == "FUTUJP" else "USD"
            return

        if trading_mode == "paper":
            if not current_firm or current_firm == live_firm:
                system_setting.security_firm = paper_firm
                system_setting.currency = "USD" if paper_firm == "FUTUINC" else "JPY"

    @staticmethod
    def _invalidate_mode_caches() -> None:
        """paper/live 切替後に broker キャッシュと設定キャッシュを破棄する。"""
        market_data_cache.invalidate_prefix("broker:")
        invalidate_cycle_settings()

    def _resolved_connection_settings(self, system_setting) -> dict[str, str]:
        """TradingProfile 解決後の接続設定を返す。

        Args:
            system_setting: SystemSetting ORM 行。

        Returns:
            security_firm / market / currency を含む dict。
        """
        from app.factories.broker_factory import BrokerFactory

        profile = BrokerFactory.create_from_db(self.db, self.settings).profile
        return {
            "security_firm": profile.security_firm_str,
            "market": profile.market_str,
            "currency": profile.currency_str,
        }
