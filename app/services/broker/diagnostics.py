"""証券会社接続・診断サービス。OpenD 疎通・口座情報の読み取り専用取得を担当する。"""

from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerConnectionResponse,
    BrokerOrderTypesResponse,
    BrokerPermissionsResponse,
    BrokerStatusResponse,
    BrokerTradingInfoResponse,
)


class BrokerDiagnosticsService:
    """OpenD / moomoo SDK の疎通確認と口座・権限情報の取得を担当するサービス。"""

    def __init__(self, settings: Settings, db: Optional[Session] = None) -> None:
        """BrokerGateway を生成する。

        status / connection は DB 不要（OpenD 到達性のみ）。
        口座・権限系は ``db`` 指定時に system_settings を反映した接続先を使う。

        Args:
            settings: アプリケーション設定。
            db: SQLAlchemy セッション。None のときは .env 既定のみで Broker を生成。

        Returns:
            None。
        """
        if db is not None:
            # 口座照会は trading_mode / security_firm が DB 設定に依存する
            self._broker: BrokerGateway = BrokerFactory.create_from_db(db, settings)
        else:
            # TCP 疎通・SDK 接続確認はホスト/ポートのみで足りる
            self._broker = BrokerFactory.create(settings)

    def check_opend_status(self) -> BrokerStatusResponse:
        """OpenD の TCP ポート疎通のみを確認する（SDK 未使用）。

        Returns:
            BrokerStatusResponse（到達不可時も例外ではなく status=error で返る）。
        """
        # BrokerGateway へ TCP 疎通確認を委譲
        return self._broker.check_opend_status()

    def check_sdk_connection(self) -> BrokerConnectionResponse:
        """moomoo SDK 経由の OpenD 接続状態を確認する。

        Returns:
            BrokerConnectionResponse（qot/trd ログイン状態を含む）。
        """
        # BrokerGateway へ SDK 接続確認を委譲
        return self._broker.check_sdk_connection()

    def get_account_information(self) -> BrokerAccountResponse:
        """口座一覧と資金情報を取得する。

        Returns:
            BrokerAccountResponse。
        """
        # BrokerGateway へ口座照会を委譲
        return self._broker.get_account_information()

    def get_permissions(self) -> BrokerPermissionsResponse:
        """口座権限の要約（利用可能市場・口座種別）を取得する。

        Returns:
            BrokerPermissionsResponse。
        """
        # BrokerGateway へ権限照会を委譲
        return self._broker.get_permissions()

    def get_capabilities(self, *, symbol: str, price: float) -> BrokerCapabilitiesResponse:
        """取引権限・設定市場・許可注文種別の整合性を一括確認する。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo 照会に使う価格。

        Returns:
            BrokerCapabilitiesResponse。
        """
        # BrokerGateway へ取引能力照会を委譲
        return self._broker.get_capabilities(symbol=symbol, price=price)

    def get_trading_info(
        self,
        *,
        symbol: str,
        order_type: str,
        price: float,
    ) -> BrokerTradingInfoResponse:
        """指定条件での最大取引可能数量を照会する。

        Args:
            symbol: 対象銘柄（例: US.AAPL）。
            order_type: 注文種別（例: NORMAL）。
            price: 照会に使う価格。

        Returns:
            BrokerTradingInfoResponse。
        """
        # BrokerGateway へ取引可能数量照会を委譲
        return self._broker.get_trading_info(symbol=symbol, order_type=order_type, price=price)

    def check_order_types(
        self,
        *,
        symbol: str,
        price: float,
        order_types: Optional[list[str]],
    ) -> BrokerOrderTypesResponse:
        """注文種別ごとの利用可否を確認する。

        Args:
            symbol: 対象銘柄（例: US.AAPL）。
            price: 確認に使う価格。
            order_types: 確認する種別。None のとき Broker 側既定（NORMAL/MARKET 等）。

        Returns:
            BrokerOrderTypesResponse。
        """
        # BrokerGateway へ注文種別確認を委譲
        return self._broker.check_order_types(symbol=symbol, price=price, order_types=order_types)
