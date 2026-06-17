"""マーケットデータ取得サービス。スナップショット・ローソク足の読み取り専用取得を担当する。"""

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse


class MarketDataService:
    """BrokerGateway 経由でマーケットデータを取得するサービス（注文送信は行わない）。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        """DB の system_settings を反映した BrokerGateway を生成する。

        Args:
            db: SQLAlchemy セッション（証券会社・市場の解決に使用）。
            settings: OpenD 接続先などアプリケーション設定。
        """
        # paper/live や security_firm は DB 優先で BrokerFactory が解決する
        self._broker: BrokerGateway = BrokerFactory.create_from_db(db, settings)

    def get_snapshots(self, symbols: list[str]) -> MarketSnapshotResponse:
        """指定銘柄のスナップショット（現在値・気配・出来高など）を取得する。

        Args:
            symbols: 銘柄コードのリスト（例: US.AAPL）。

        Returns:
            MarketSnapshotResponse。``status != "ok"`` のとき API 層が HTTP 503 に変換する。
        """
        # BrokerGateway へ委譲（キャッシュ・エラーハンドリングは gateway 側）
        return self._broker.get_market_snapshot(symbols)

    def get_candles(
        self,
        *,
        symbol: str,
        ktype: str,
        count: int,
    ) -> MarketCandlesResponse:
        """指定銘柄のローソク足を取得する。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            ktype: 足種別（例: K_1M）。
            count: 取得件数（1〜1000）。

        Returns:
            MarketCandlesResponse。``status != "ok"`` のとき API 層が HTTP 503 に変換する。
        """
        # BrokerGateway へ委譲
        return self._broker.get_market_candles(symbol=symbol, ktype=ktype, count=count)
