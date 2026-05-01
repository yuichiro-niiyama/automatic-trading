import importlib
import math
import socket
from types import ModuleType
from typing import Any

from app.core.config import Settings
from app.schemas.broker import BrokerConnectionResponse, BrokerStatusResponse
from app.schemas.market import MarketSnapshotResponse


class BrokerService:
    """moomoo/OpenD 連携を担当するサービス。

    API 層から OpenD への接続確認やマーケットデータ取得を呼び出すための窓口です。
    現段階では安全性を優先し、注文送信や口座操作は扱いません。
    """

    def __init__(self, settings: Settings, sdk: ModuleType | None = None) -> None:
        """設定と SDK を受け取ってサービスを初期化する。

        `sdk` はテスト用の差し替え口です。本番では指定せず、`moomoo` パッケージを遅延 import します。
        """

        self.settings = settings
        self.sdk = sdk

    def check_opend_status(self) -> BrokerStatusResponse:
        """OpenD の TCP ポートに接続できるかを確認する。

        SDK を使わないため軽量です。OpenD の起動確認や host/port 設定ミスの切り分けに使います。
        """

        host = self.settings.moomoo_opend_host
        port = self.settings.moomoo_opend_port

        try:
            # ここでは接続できるかだけを確認し、OpenD へコマンドは送らない。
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

    def check_sdk_connection(self) -> BrokerConnectionResponse:
        """moomoo SDK 経由で OpenD のグローバル状態を確認する。

        `get_global_state()` は OpenD のプログラム状態やログイン状態を返すため、
        Phase2 の接続確認として最初に見るべき情報をまとめて取得できます。
        """

        host = self.settings.moomoo_opend_host
        port = self.settings.moomoo_opend_port

        try:
            sdk = self._load_sdk()
            quote_ctx = sdk.OpenQuoteContext(host=host, port=port)
            try:
                ret, data = quote_ctx.get_global_state()
            finally:
                # moomoo SDK は接続数を消費するため、短時間の確認でも必ず close する。
                quote_ctx.close()
        except Exception as exc:
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.settings.moomoo_trading_env,
                market=self.settings.moomoo_market,
                message=f"moomoo SDK connection failed: {exc}",
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.settings.moomoo_trading_env,
                market=self.settings.moomoo_market,
                message=str(data),
            )

        # SDK の戻り値には pandas/numpy 型が混ざるため、API レスポンス前に JSON 化しやすい形へ整える。
        normalized = self._normalize_payload(data)
        return BrokerConnectionResponse(
            status="ok",
            host=host,
            port=port,
            trading_env=self.settings.moomoo_trading_env,
            market=self.settings.moomoo_market,
            qot_logined=bool(normalized.get("qot_logined")) if isinstance(normalized, dict) else None,
            trd_logined=bool(normalized.get("trd_logined")) if isinstance(normalized, dict) else None,
            server_version=str(normalized.get("server_ver")) if isinstance(normalized, dict) else None,
            program_status=str(normalized.get("program_status_type")) if isinstance(normalized, dict) else None,
            message="moomoo SDK connection is ready.",
            raw=normalized if isinstance(normalized, dict) else {"data": normalized},
        )

    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """指定された銘柄コードのマーケットスナップショットを取得する。

        例: `US.AAPL`, `US.MSFT`。戻り値には現在値、気配値、出来高など SDK が返す情報を含めます。
        """

        host = self.settings.moomoo_opend_host
        port = self.settings.moomoo_opend_port

        try:
            sdk = self._load_sdk()
            quote_ctx = sdk.OpenQuoteContext(host=host, port=port)
            try:
                ret, data = quote_ctx.get_market_snapshot(symbols)
            finally:
                # スナップショット取得だけでも SDK 接続は明示的に閉じる。
                quote_ctx.close()
        except Exception as exc:
            return MarketSnapshotResponse(status="error", symbols=symbols, rows=[], message=str(exc))

        if ret != getattr(sdk, "RET_OK", 0):
            return MarketSnapshotResponse(status="error", symbols=symbols, rows=[], message=str(data))

        rows = self._dataframe_to_rows(data)
        return MarketSnapshotResponse(status="ok", symbols=symbols, rows=rows, message="Market snapshot retrieved.")

    def _load_sdk(self) -> ModuleType:
        """moomoo SDK を読み込む。

        テストではダミー SDK を注入できるため、OpenD がなくてもサービスの変換ロジックを検証できます。
        """

        if self.sdk is not None:
            return self.sdk

        try:
            return importlib.import_module("moomoo")
        except ImportError as exc:
            raise RuntimeError("moomoo-api package is not installed.") from exc

    def _dataframe_to_rows(self, data: Any) -> list[dict[str, Any]]:
        """SDK の DataFrame 風データを API レスポンス用の行リストへ変換する。"""

        if hasattr(data, "to_dict"):
            return [self._normalize_payload(row) for row in data.to_dict(orient="records")]

        normalized = self._normalize_payload(data)
        if isinstance(normalized, list):
            return [row if isinstance(row, dict) else {"value": row} for row in normalized]
        if isinstance(normalized, dict):
            return [normalized]
        return [{"value": normalized}]

    def _normalize_payload(self, value: Any) -> Any:
        """SDK の戻り値を JSON で扱いやすい Python 標準型へ正規化する。

        moomoo SDK は pandas / numpy の型や NaN を返すことがあるため、
        Swagger やフロントで扱いやすいように再帰的に変換します。
        """

        if isinstance(value, dict):
            return {str(key): self._normalize_payload(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._normalize_payload(item) for item in value]
        # JSON には NaN がないため、欠損値は None として返す。
        if isinstance(value, float) and math.isnan(value):
            return None
        if hasattr(value, "item"):
            return self._normalize_payload(value.item())
        return value
