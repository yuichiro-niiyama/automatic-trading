import socket

from app.core.config import Settings
from app.schemas.broker import BrokerStatusResponse


class BrokerService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check_opend_status(self) -> BrokerStatusResponse:
        host = self.settings.moomoo_opend_host
        port = self.settings.moomoo_opend_port

        try:
            with socket.create_connection((host, port), timeout=3):
                return BrokerStatusResponse(
                    status="ok",
                    host=host,
                    port=port,
                    trading_env=self.settings.moomoo_trading_env,
                    market=self.settings.moomoo_market,
                    message="OpenD is reachable.",
                )
        except OSError as exc:
            return BrokerStatusResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.settings.moomoo_trading_env,
                market=self.settings.moomoo_market,
                message=f"OpenD is not reachable: {exc}",
            )
