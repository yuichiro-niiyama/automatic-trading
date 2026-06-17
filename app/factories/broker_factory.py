"""BrokerGateway インスタンス生成ファクトリ。"""

from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.interfaces.broker_gateway import BrokerGateway
from app.repositories.system_setting_repository import SystemSettingRepository
from app.services.broker.service import BrokerService
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


class BrokerFactory:
    """DB 設定を反映した BrokerGateway を生成する。"""

    @staticmethod
    def create(
        settings: Settings,
        db_system: Optional[object] = None,
        client: Optional[MoomooClient] = None,
    ) -> BrokerGateway:
        """TradingProfile を解決して BrokerService を返す。

        Args:
            settings: アプリケーション設定。
            db_system: system_settings 行。未指定時は env のみで解決。
            client: 共有 MoomooClient。未指定時は新規生成。

        Returns:
            BrokerGateway 実装（BrokerService）。
        """
        if client is None:
            # 共有クライアント未指定時は OpenD 接続先から新規生成
            client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
        profile = TradingProfile.create(client, settings, db_system=db_system)
        return BrokerService(client, profile)

    @staticmethod
    def create_from_db(db: Session, settings: Settings) -> BrokerGateway:
        """DB の system_settings を読み込んで BrokerGateway を生成する。

        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。

        Returns:
            BrokerGateway 実装（BrokerService）。
        """
        system_setting = SystemSettingRepository(db).get_latest()
        return BrokerFactory.create(settings, db_system=system_setting)
