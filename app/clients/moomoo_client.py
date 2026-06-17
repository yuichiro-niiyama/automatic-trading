"""moomoo SDK のラッパー。接続管理とコンテキスト生成を一元化する。"""

import importlib
from contextlib import contextmanager
from types import ModuleType
from typing import Optional, Any


class MoomooClient:
    """moomoo SDK ラッパー。

    SDK の遅延ロード、OpenQuoteContext / OpenSecTradeContext の生成と
    try/finally を一元管理し、呼び出し元のボイラープレートを除去する。
    sdk パラメータはテスト時の mock 注入用。
    """

    def __init__(self, host: str, port: int, sdk: Optional[ModuleType] = None) -> None:
        """OpenD 接続先とオプションの SDK モジュールを保持する。

        Args:
            host: OpenD ホスト。
            port: OpenD ポート。
            sdk: テスト用 mock 注入。省略時は moomoo を遅延 import。
        """
        self._host = host
        self._port = port
        self._sdk = sdk

    @property
    def host(self) -> str:
        """OpenD 接続ホストを返す。"""
        return self._host

    @property
    def port(self) -> int:
        """OpenD 接続ポートを返す。"""
        return self._port

    @property
    def sdk(self) -> ModuleType:
        """moomoo パッケージを遅延ロードして返す。

        Returns:
            import 済み moomoo モジュール。

        Raises:
            RuntimeError: moomoo-api パッケージが未インストールの場合。
        """
        if self._sdk is None:
            try:
                self._sdk = importlib.import_module("moomoo")
            except ImportError as exc:
                raise RuntimeError("moomoo-api package is not installed.") from exc
        return self._sdk

    @contextmanager
    def quote_context(self) -> Any:
        """OpenQuoteContext を生成し、ブロック終了時に close する。

        Yields:
            moomoo.OpenQuoteContext インスタンス。
        """
        ctx = self.sdk.OpenQuoteContext(host=self._host, port=self._port)
        try:
            yield ctx
        finally:
            # 接続リーク防止のため必ず close
            ctx.close()

    @contextmanager
    def trade_context(self, market: Any, security_firm: Any) -> Any:
        """OpenSecTradeContext を生成し、ブロック終了時に close する。

        Args:
            market: TrdMarket 定数（TrdMarket.US など）。
            security_firm: SecurityFirm 定数（SecurityFirm.FUTUJP など）。

        Yields:
            moomoo.OpenSecTradeContext インスタンス。
        """
        ctx = self.sdk.OpenSecTradeContext(
            filter_trdmarket=market,
            host=self._host,
            port=self._port,
            security_firm=security_firm,
        )
        try:
            yield ctx
        finally:
            # 取引コンテキストも必ず close して接続を解放
            ctx.close()