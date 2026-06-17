"""OpenD / moomoo SDK の接続確認。BrokerService から切り出した。"""

import socket
from typing import Any, Callable

from app.core.trading_constants import BROKER_OPEND_CONNECT_TIMEOUT_SEC
from app.schemas.broker import BrokerConnectionResponse, BrokerStatusResponse
from app.services.broker.sdk_payload import build_sdk_error_message
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


class BrokerConnectionCheck:
    """OpenD ポート到達性と SDK グローバル状態の確認を担当する。"""

    def __init__(
        self,
        client: MoomooClient,
        profile: TradingProfile,
        *,
        normalize_payload: Callable[[Any], Any],
    ) -> None:
        """Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル。
            normalize_payload: SDK 戻り値を JSON 互換へ正規化する関数。
        """
        self.client = client
        self.profile = profile
        self._normalize_payload = normalize_payload

    def check_opend_status(self) -> BrokerStatusResponse:
        """OpenD の TCP ポートに接続できるかを確認する。

        SDK を使わないため軽量です。OpenD の起動確認や host/port 設定ミスの切り分けに使います。
        """
        host = self.client.host
        port = self.client.port

        try:
            # ここでは接続できるかだけを確認し、OpenD へコマンドは送らない。
            with socket.create_connection((host, port), timeout=BROKER_OPEND_CONNECT_TIMEOUT_SEC):
                return BrokerStatusResponse(
                    status="ok",
                    host=host,
                    port=port,
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    message="OpenD is reachable.",
                )
        except OSError as exc:
            return BrokerStatusResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=f"OpenD is not reachable: {exc}",
            )

    def check_sdk_connection(self) -> BrokerConnectionResponse:
        """moomoo SDK 経由で OpenD のグローバル状態を確認する。

        `get_global_state()` は OpenD のプログラム状態やログイン状態を返すため、
        Phase2 の接続確認として最初に見るべき情報をまとめて取得できます。
        """
        host = self.client.host
        port = self.client.port

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                ret, data = quote_ctx.get_global_state()
        except Exception as exc:
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=build_sdk_error_message("get_global_state", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=str(data),
            )

        # SDK の戻り値には pandas/numpy 型が混ざるため、API レスポンス前に JSON 化しやすい形へ整える。
        normalized = self._normalize_payload(data)
        return BrokerConnectionResponse(
            status="ok",
            host=host,
            port=port,
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            qot_logined=bool(normalized.get("qot_logined")) if isinstance(normalized, dict) else None,
            trd_logined=bool(normalized.get("trd_logined")) if isinstance(normalized, dict) else None,
            server_version=str(normalized.get("server_ver")) if isinstance(normalized, dict) else None,
            program_status=str(normalized.get("program_status_type")) if isinstance(normalized, dict) else None,
            message="moomoo SDK connection is ready.",
            raw=normalized if isinstance(normalized, dict) else {"data": normalized},
        )
