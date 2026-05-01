from typing import Any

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
    qot_logined: bool | None = Field(default=None, description="マーケットデータサーバへログイン済みか。")
    trd_logined: bool | None = Field(default=None, description="取引サーバへログイン済みか。")
    server_version: str | None = Field(default=None, description="OpenD サーババージョン。", examples=["1004"])
    program_status: str | None = Field(default=None, description="OpenD のプログラム状態。", examples=["READY"])
    message: str = Field(description="SDK 接続確認の補足メッセージ。", examples=["moomoo SDK connection is ready."])
    raw: dict[str, Any] | None = Field(default=None, description="OpenD から返された生データ。調査用。")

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
