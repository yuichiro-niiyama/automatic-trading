"""moomoo 注文の発行・キャンセル・ステータス照会。BrokerService から切り出した実行層。"""

from typing import Any, Callable, Optional

from app.services.broker.sdk_payload import build_sdk_error_message, dataframe_to_rows
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


def get_order_type(sdk: Any, order_type: str) -> Any:
    """文字列の注文種別を SDK の OrderType 定数へ変換する。

    Args:
        sdk: moomoo SDK モジュール。
        order_type: 注文種別文字列（NORMAL / MARKET 等）。

    Returns:
        SDK の OrderType 定数。

    Raises:
        ValueError: SDK に存在しない注文種別の場合。
    """
    normalized = order_type.upper()
    if not hasattr(sdk.OrderType, normalized):
        raise ValueError(f"Unsupported order type: {order_type}")
    return getattr(sdk.OrderType, normalized)


class BrokerOrderExecution:
    """place_order / cancel_order / sync_order_status の SDK 呼び出しを担当する。"""

    def __init__(self, client: MoomooClient, profile: TradingProfile) -> None:
        """Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル（モード・市場・証券会社）。

        Returns:
            None。
        """
        self.client = client
        self.profile = profile
        self._build_trade_query_kwargs: Optional[Callable[[Any, Any], dict[str, Any]]] = None

    def bind_trade_query_builder(
        self, build_trade_query_kwargs: Callable[[Any, Any], dict[str, Any]]
    ) -> None:
        """acc_id 解決済みの取引照会 kwargs を組み立てる関数を登録する。

        BrokerService 初期化後に ``_build_trade_query_kwargs`` を渡す。

        Args:
            build_trade_query_kwargs: (sdk, trade_ctx) → kwargs の関数。

        Returns:
            None。
        """
        self._build_trade_query_kwargs = build_trade_query_kwargs

    def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: float,
        price: Optional[float] = None,
        session: Optional[str] = None,
    ) -> dict:
        """moomoo SDK 経由で注文を発行する。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            side: 売買方向（BUY / SELL）。
            order_type: 注文種別（MARKET / NORMAL 等）。
            qty: 注文数量。
            price: 指値価格。成行時は 0。
            session: セッション（RTH / ETH / ALL）。paper では未指定推奨。

        Returns:
            ``status`` / ``broker_order_id`` / ``message`` を含む dict。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return {
                "status": "error",
                "broker_order_id": None,
                "message": "Trade query builder is not bound.",
            }

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                # 売買方向・注文種別を SDK 定数へ変換
                trd_side = sdk.TrdSide.BUY if side.upper() == "BUY" else sdk.TrdSide.SELL
                otype = get_order_type(sdk, order_type)
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)

                place_kwargs: dict[str, Any] = {
                    "code": symbol,
                    "price": price or 0.0,
                    "qty": qty,
                    "trd_side": trd_side,
                    "order_type": otype,
                }
                place_kwargs.update(query_kwargs)

                session_name = (session or "").upper()
                # 明示セッションがあれば SDK 定数へ変換
                if session_name and hasattr(sdk, "Session") and hasattr(sdk.Session, session_name):
                    place_kwargs["session"] = getattr(sdk.Session, session_name)
                elif self.profile.trading_mode == "live":
                    # live のみデフォルトで全セッション（時間外含む）
                    place_kwargs["session"] = sdk.Session.ALL
                # paper は session 未指定（ALL は「Paper trading does not support overnight」で拒否される）

                if session_name in {"ETH", "ALL"}:
                    # 時間外セッション指定時は RTH 外約定を許可
                    place_kwargs["fill_outside_rth"] = True

                ret, data = trade_ctx.place_order(**place_kwargs)

        except Exception as exc:
            # SDK 接続・place_order 例外
            return {
                "status": "error",
                "broker_order_id": None,
                "message": build_sdk_error_message("place_order", exc),
            }

        if ret != getattr(sdk, "RET_OK", 0):
            # place_order が RET_OK 以外
            return {"status": "error", "broker_order_id": None, "message": str(data)}

        rows = dataframe_to_rows(data)
        if not rows:
            # 成功コードだが注文行が空
            return {"status": "error", "broker_order_id": None, "message": "No order data returned."}

        order_id = str(rows[0].get("order_id", ""))
        return {"status": "ok", "broker_order_id": order_id, "message": "Order placed."}

    def cancel_order(self, broker_order_id: str) -> dict:
        """moomoo SDK 経由で注文をキャンセルする。

        Args:
            broker_order_id: moomoo 側の注文 ID。

        Returns:
            ``status`` / ``message`` を含む dict。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return {"status": "error", "message": "Trade query builder is not bound."}

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                # modify_order(CANCEL) で注文取消
                ret, data = trade_ctx.modify_order(
                    modify_order_op=sdk.ModifyOrderOp.CANCEL,
                    order_id=broker_order_id,
                    qty=0,
                    price=0.0,
                    **query_kwargs,
                )

        except Exception as exc:
            # SDK 接続・キャンセル例外
            return {"status": "error", "message": build_sdk_error_message("cancel_order", exc)}

        if ret != getattr(sdk, "RET_OK", 0):
            # modify_order(CANCEL) が RET_OK 以外
            return {"status": "error", "message": str(data)}
        return {"status": "ok", "message": "Order canceled."}

    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict]:
        """当日の注文一覧を moomoo から取得する。

        Args:
            broker_order_id: 指定時は該当 ID の行のみ返す。None は全件。

        Returns:
            注文行 dict のリスト。エラー時は status=error の 1 要素リスト。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return [{"status": "error", "message": "Trade query builder is not bound."}]

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                # 当日注文一覧を order_list_query で取得
                ret, data = trade_ctx.order_list_query(
                    order_market=self.profile.market,
                    **query_kwargs,
                )

        except Exception as exc:
            # SDK 接続・照会例外
            return [{"status": "error", "message": build_sdk_error_message("order_list_query", exc)}]

        if ret != getattr(sdk, "RET_OK", 0):
            # order_list_query が RET_OK 以外
            return [{"status": "error", "message": str(data)}]

        rows = dataframe_to_rows(data)
        if broker_order_id:
            # 特定 ID 指定時は該当行のみフィルタ
            rows = [r for r in rows if str(r.get("order_id", "")) == broker_order_id]
        return rows
