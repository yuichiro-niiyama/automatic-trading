"""moomoo/OpenD 連携。BrokerGateway 実装（``BrokerService``）の公開パッケージ。

サブモジュール（``diagnostics`` / ``market_data`` 等）は循環 import 回避のため
必要なものだけ直接 import する。
"""

from app.services.broker.service import BrokerService

__all__ = ["BrokerService"]
