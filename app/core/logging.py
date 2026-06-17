from __future__ import annotations

from typing import Optional

import logging

from app.core.config import get_settings


def setup_logging() -> None:
    """アプリケーションのログレベルとフォーマットを設定する。

    Settings から app_log_level を読み取り、標準の logging を構成する。
    """
    settings = get_settings()
    # 不正なレベル名は INFO にフォールバック
    logging.basicConfig(
        level=getattr(logging, settings.app_log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
