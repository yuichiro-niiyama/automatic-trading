from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """インフラ接続設定を環境変数から読み込む。

    取引設定（trading_mode, 証券会社, 市場など）は system_settings テーブルで管理する。
    """

    app_env: str = Field(default="local", alias="APP_ENV")
    app_log_level: str = Field(default="INFO", alias="APP_LOG_LEVEL")
    database_url: str = Field(
        default="postgresql+psycopg2://postgres:postgres@db:5432/trading",
        alias="DATABASE_URL",
    )
    moomoo_opend_host: str = Field(default="127.0.0.1", alias="MOOMOO_OPEND_HOST")
    moomoo_opend_port: int = Field(default=11111, alias="MOOMOO_OPEND_PORT")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Settings のシングルトンを返す（lru_cache で初回のみ .env を読み込む）。

    Returns:
        キャッシュされた Settings インスタンス。
    """
    # 初回呼び出し時のみ Settings() が実行され、以降はキャッシュを返す
    return Settings()
