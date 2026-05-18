from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """アプリケーション設定を環境変数から読み込む Pydantic Settings クラス。"""

    app_env: str = Field(default="local", alias="APP_ENV")
    app_log_level: str = Field(default="INFO", alias="APP_LOG_LEVEL")
    database_url: str = Field(
        default="postgresql+psycopg2://postgres:postgres@db:5432/trading",
        alias="DATABASE_URL",
    )
    moomoo_opend_host: str = Field(default="127.0.0.1", alias="MOOMOO_OPEND_HOST")
    moomoo_opend_port: int = Field(default=11111, alias="MOOMOO_OPEND_PORT")
    moomoo_trading_env: str = Field(default="paper", alias="MOOMOO_TRADING_ENV")
    moomoo_market: str = Field(default="US", alias="MOOMOO_MARKET")
    moomoo_security_firm: str = Field(default="FUTUINC", alias="MOOMOO_SECURITY_FIRM")
    moomoo_allowed_order_types: str = Field(default="NORMAL,MARKET", alias="MOOMOO_ALLOWED_ORDER_TYPES")
    moomoo_allowed_order_types_paper: str = Field(default="", alias="MOOMOO_ALLOWED_ORDER_TYPES_PAPER")
    moomoo_allowed_order_types_live: str = Field(default="", alias="MOOMOO_ALLOWED_ORDER_TYPES_LIVE")
    moomoo_security_firm_paper: str = Field(default="", alias="MOOMOO_SECURITY_FIRM_PAPER")
    moomoo_security_firm_live: str = Field(default="", alias="MOOMOO_SECURITY_FIRM_LIVE")
    moomoo_currency_paper: str = Field(default="", alias="MOOMOO_CURRENCY_PAPER")
    moomoo_currency_live: str = Field(default="", alias="MOOMOO_CURRENCY_LIVE")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Settings のシングルトンを返す（lru_cache で初回のみ .env を読み込む）。

    Returns:
        キャッシュされた Settings インスタンス。
    """
    return Settings()
