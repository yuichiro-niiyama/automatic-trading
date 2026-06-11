from typing import Any

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class BrokerStatusResponse(BaseModel):
    """OpenD の TCP 疎通確認結果を表すレスポンス。"""

    status: str = Field(description="疎通結果。成功時は ok、失敗時は error。", examples=["ok"])
    host: str = Field(description="OpenD の接続先ホスト。", examples=["127.0.0.1"])
    port: int = Field(description="OpenD の接続先ポート。", examples=[11111])
    trading_env: str = Field(description="取引環境。paper / live など。", examples=["paper"])
    market: str = Field(description="主対象市場。", examples=["US"])
    message: str = Field(description="疎通確認の補足メッセージ。", examples=["OpenD is reachable."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "host": "127.0.0.1",
                "port": 11111,
                "trading_env": "paper",
                "market": "US",
                "message": "OpenD is reachable.",
            }
        }
    )


class BrokerConnectionResponse(BaseModel):
    """moomoo SDK 経由で取得した OpenD 接続状態を表すレスポンス。"""

    status: str = Field(description="SDK 接続結果。成功時は ok、失敗時は error。", examples=["ok"])
    host: str = Field(description="OpenD の接続先ホスト。", examples=["127.0.0.1"])
    port: int = Field(description="OpenD の接続先ポート。", examples=[11111])
    trading_env: str = Field(description="取引環境。paper / live など。", examples=["paper"])
    market: str = Field(description="主対象市場。", examples=["US"])
    qot_logined: Optional[bool] = Field(default=None, description="マーケットデータサーバへログイン済みか。")
    trd_logined: Optional[bool] = Field(default=None, description="取引サーバへログイン済みか。")
    server_version: Optional[str] = Field(default=None, description="OpenD サーババージョン。", examples=["1004"])
    program_status: Optional[str] = Field(default=None, description="OpenD のプログラム状態。", examples=["READY"])
    message: str = Field(description="SDK 接続確認の補足メッセージ。", examples=["moomoo SDK connection is ready."])
    raw: Optional[dict[str, Any]] = Field(default=None, description="OpenD から返された生データ。調査用。")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "host": "127.0.0.1",
                "port": 11111,
                "trading_env": "paper",
                "market": "US",
                "qot_logined": True,
                "trd_logined": True,
                "server_version": "1004",
                "program_status": "READY",
                "message": "moomoo SDK connection is ready.",
                "raw": {
                    "market_us": "PRE_MARKET_BEGIN",
                    "server_ver": "1004",
                    "qot_logined": True,
                    "trd_logined": True,
                    "program_status_type": "READY",
                },
            }
        }
    )


class BrokerAccountResponse(BaseModel):
    """口座一覧と資金情報を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="取得対象の市場。", examples=["US"])
    accounts: list[dict[str, Any]] = Field(description="OpenD から取得した口座一覧。")
    funds: list[dict[str, Any]] = Field(description="OpenD から取得した資金情報。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker account information retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "accounts": [
                    {
                        "acc_id": 12345678,
                        "trd_env": "SIMULATE",
                        "acc_type": "MARGIN",
                        "trdmarket_auth": ["US"],
                        "acc_status": "ACTIVE",
                    }
                ],
                "funds": [
                    {
                        "power": 100000.0,
                        "total_assets": 100000.0,
                        "cash": 100000.0,
                        "market_val": 0.0,
                    }
                ],
                "message": "Broker account information retrieved.",
            }
        }
    )


class BrokerPositionsResponse(BaseModel):
    """保有ポジション一覧を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="取得対象の市場。", examples=["US"])
    positions: list[dict[str, Any]] = Field(description="OpenD から取得したポジション一覧。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker positions retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "positions": [
                    {
                        "code": "US.AAPL",
                        "stock_name": "Apple",
                        "qty": 10,
                        "cost_price": 250.0,
                        "market_val": 2713.5,
                        "pl_val": 213.5,
                    }
                ],
                "message": "Broker positions retrieved.",
            }
        }
    )


class BrokerOrdersResponse(BaseModel):
    """注文一覧を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="取得対象の市場。", examples=["US"])
    history: bool = Field(description="履歴注文を取得したか。false の場合は当日注文。", examples=[False])
    orders: list[dict[str, Any]] = Field(description="OpenD から取得した注文一覧。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker orders retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "history": False,
                "orders": [
                    {
                        "order_id": "123456789",
                        "code": "US.AAPL",
                        "stock_name": "Apple",
                        "trd_side": "BUY",
                        "order_type": "NORMAL",
                        "order_status": "SUBMITTED",
                        "qty": 10,
                        "price": 250.0,
                    }
                ],
                "message": "Broker orders retrieved.",
            }
        }
    )


class BrokerExecutionsResponse(BaseModel):
    """約定一覧を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="取得対象の市場。", examples=["US"])
    history: bool = Field(description="履歴約定を取得したか。false の場合は当日約定。", examples=[False])
    executions: list[dict[str, Any]] = Field(description="OpenD から取得した約定一覧。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker executions retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "history": False,
                "executions": [
                    {
                        "deal_id": "987654321",
                        "order_id": "123456789",
                        "code": "US.AAPL",
                        "stock_name": "Apple",
                        "trd_side": "BUY",
                        "qty": 10,
                        "price": 250.0,
                    }
                ],
                "message": "Broker executions retrieved.",
            }
        }
    )


class BrokerPermissionsResponse(BaseModel):
    """口座権限の要約情報を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="主対象市場。", examples=["US"])
    available_markets: list[str] = Field(description="口座が持つ取引市場権限。")
    available_acc_types: list[str] = Field(description="利用可能な口座種別。")
    account_count: int = Field(description="取得できた口座数。", examples=[1])
    accounts: list[dict[str, Any]] = Field(description="OpenD から取得した口座一覧。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker permissions retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "available_markets": ["US"],
                "available_acc_types": ["MARGIN"],
                "account_count": 1,
                "accounts": [
                    {
                        "acc_id": 12345678,
                        "trd_env": "SIMULATE",
                        "acc_type": "MARGIN",
                        "trdmarket_auth": ["US"],
                        "acc_status": "ACTIVE",
                    }
                ],
                "message": "Broker permissions retrieved.",
            }
        }
    )


class BrokerCapabilityOrderType(BaseModel):
    """注文種別の最終確認結果。"""

    order_type: str = Field(description="確認対象の注文種別。", examples=["NORMAL"])
    supported: bool = Field(description="現在の環境設定と権限で利用可能か。", examples=[True])
    message: str = Field(description="確認結果の補足メッセージ。", examples=["ok"])


class BrokerCapabilitiesResponse(BaseModel):
    """取引権限・市場・注文種別の最終確認結果を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="確認対象の取引環境。", examples=["paper"])
    configured_market: str = Field(description="設定ファイル上の対象市場。", examples=["US"])
    available_markets: list[str] = Field(description="口座権限上、利用可能な市場。")
    market_supported: bool = Field(description="設定市場が口座権限に含まれるか。", examples=[True])
    available_acc_types: list[str] = Field(description="利用可能な口座種別。")
    allowed_order_types: list[str] = Field(description="設定上、利用を許可している注文種別。")
    order_type_checks: list[BrokerCapabilityOrderType] = Field(description="注文種別ごとの最終確認結果。")
    message: str = Field(description="確認処理の補足メッセージ。", examples=["Broker capabilities retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "configured_market": "US",
                "available_markets": ["US"],
                "market_supported": True,
                "available_acc_types": ["MARGIN"],
                "allowed_order_types": ["NORMAL", "MARKET"],
                "order_type_checks": [
                    {"order_type": "NORMAL", "supported": True, "message": "ok"},
                    {"order_type": "MARKET", "supported": False, "message": "unsupported in current environment"},
                ],
                "message": "Broker capabilities retrieved.",
            }
        }
    )


class BrokerTradingInfoResponse(BaseModel):
    """指定銘柄・注文種別に対する取引可能数量情報を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    trading_env: str = Field(description="取得対象の取引環境。", examples=["paper"])
    market: str = Field(description="取得対象の市場。", examples=["US"])
    symbol: str = Field(description="対象銘柄コード。", examples=["US.AAPL"])
    order_type: str = Field(description="注文種別。", examples=["NORMAL"])
    price: float = Field(description="照会時に使用した価格。", examples=[250.0])
    rows: list[dict[str, Any]] = Field(description="acctradinginfo_query の戻り値。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Broker trading info retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "symbol": "US.AAPL",
                "order_type": "NORMAL",
                "price": 250.0,
                "rows": [
                    {
                        "max_cash_buy": 0.0,
                        "max_cash_and_margin_buy": 1500.0,
                        "max_position_sell": 0.0,
                        "max_sell_short": 0.0,
                        "max_buy_back": 0.0,
                    }
                ],
                "message": "Broker trading info retrieved.",
            }
        }
    )


class BrokerOrderTypeCheck(BaseModel):
    """単一注文種別の確認結果。"""

    order_type: str = Field(description="確認対象の注文種別。", examples=["NORMAL"])
    supported: bool = Field(description="指定条件で利用可能か。", examples=[True])
    message: str = Field(description="確認結果の補足メッセージ。", examples=["ok"])


class BrokerOrderTypesResponse(BaseModel):
    """注文種別の利用可否一覧を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok。", examples=["ok"])
    trading_env: str = Field(description="確認対象の取引環境。", examples=["paper"])
    market: str = Field(description="確認対象の市場。", examples=["US"])
    symbol: str = Field(description="確認対象銘柄。", examples=["US.AAPL"])
    price: float = Field(description="確認時に利用する価格。", examples=[250.0])
    allowed_order_types: list[str] = Field(description="設定上、利用を許可している注文種別。")
    checks: list[BrokerOrderTypeCheck] = Field(description="注文種別ごとの確認結果。")
    message: str = Field(description="処理全体の補足メッセージ。", examples=["Order type checks completed."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "trading_env": "paper",
                "market": "US",
                "symbol": "US.AAPL",
                "price": 250.0,
                "allowed_order_types": ["NORMAL", "MARKET"],
                "checks": [
                    {"order_type": "NORMAL", "supported": True, "message": "ok"},
                    {"order_type": "MARKET", "supported": False, "message": "unsupported in current environment"},
                ],
                "message": "Order type checks completed.",
            }
        }
    )
