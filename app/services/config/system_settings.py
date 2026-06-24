"""システム設定サービス。証券会社・市場・通貨などの接続設定の取得・更新を担当する。"""

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.bot import BotModeUpdateRequest
from app.schemas.system import (
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    SystemSettingsUpdateResponse,
)
from app.infrastructure.audit import AuditService
from app.services.config.bot import BotService
from app.infrastructure.cache import market_data_cache
from app.services.trading.cycle_settings import invalidate_cycle_settings
from app.domain.trading_profile import TradingProfile


class SystemSettingsModeUpdateError(Exception):
    """取引モードの更新に失敗した場合に送出する。"""

    def __init__(self, message: str) -> None:
        """Args:
            message: BotService が返した拒否理由（緊急停止中・confirmed 未指定など）。
        """
        self.message = message
        super().__init__(message)


class SystemSettingsService:
    """システム設定（証券会社・市場・通貨・注文種別）の取得と更新を担当するサービス。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        """依存サービスを注入して初期化する。

        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
        """
        self.db = db
        self.settings = settings
        self.repo = SystemSettingRepository(db)
        self.audit = AuditService(db)

    def _broker_profile(self) -> TradingProfile:
        """DB の system_settings を反映した TradingProfile を返す。

        レスポンスの security_firm / market / currency は生 DB 列ではなく
        TradingProfile 解決結果（未設定時デフォルト含む）を使う。

        Returns:
            TradingProfile。
        """
        return BrokerFactory.create_from_db(self.db, self.settings).profile

    def get_settings(self) -> SystemSettingsResponse:
        """現在のシステム設定を API レスポンス形式で返す。

        Returns:
            SystemSettingsResponse。
        """
        setting = self.repo.get_latest()
        # 生 DB 列ではなく TradingProfile 解決結果をレスポンスに使う
        profile = self._broker_profile()

        return SystemSettingsResponse(
            trading_mode=setting.trading_mode,
            security_firm=profile.security_firm_str,
            market=profile.market_str,
            currency=profile.currency_str,
            allowed_order_types=",".join(profile.allowed_order_types),
        )

    def update_settings(self, body: SystemSettingsUpdateRequest) -> SystemSettingsUpdateResponse:
        """システム設定を部分的に更新する。

        trading_mode 変更は BotService に委譲し、confirmed や緊急停止の検証を再利用する。
        接続プロファイル変更後は broker 系キャッシュを一括無効化する。

        Args:
            body: 更新フィールド。trading_mode 変更時は ``confirmed`` が必要な場合がある。

        Returns:
            SystemSettingsUpdateResponse。

        Raises:
            SystemSettingsModeUpdateError: 取引モードの更新が拒否された場合。
        """
        setting = self.repo.get_latest()

        # モード変更は単純な列更新ではなく BotService の安全策（confirmed 等）を通す
        if body.trading_mode is not None and body.trading_mode != setting.trading_mode:
            mode_result = BotService(self.db, self.settings).update_mode(
                BotModeUpdateRequest(trading_mode=body.trading_mode, confirmed=body.confirmed)
            )
            if mode_result.current_mode != body.trading_mode:
                raise SystemSettingsModeUpdateError(mode_result.message)
            # BotService 側で system_settings を更新済みのため最新行を再取得
            setting = self.repo.get_latest()

        # 接続プロファイル列のみ部分更新（None はスキップ）
        if body.security_firm is not None:
            setting.security_firm = body.security_firm
        if body.market is not None:
            setting.market = body.market
        if body.currency is not None:
            setting.currency = body.currency
        if body.allowed_order_types is not None:
            setting.allowed_order_types = body.allowed_order_types

        self.repo.update(setting)

        # security_firm 変更で口座解決が変わるため broker キャッシュを全消去
        market_data_cache.invalidate_prefix("broker:")
        invalidate_cycle_settings()

        profile = self._broker_profile()
        audit_details = {
            "trading_mode": setting.trading_mode,
            "security_firm": profile.security_firm_str,
            "market": profile.market_str,
            "currency": profile.currency_str,
            "allowed_order_types": ",".join(profile.allowed_order_types),
        }
        self.audit.log("SYSTEM_SETTINGS_UPDATED", "system_setting", str(setting.id), audit_details)

        return SystemSettingsUpdateResponse(
            message="System settings updated.",
            trading_mode=setting.trading_mode,
            security_firm=profile.security_firm_str,
            market=profile.market_str,
            currency=profile.currency_str,
            allowed_order_types=",".join(profile.allowed_order_types),
        )
