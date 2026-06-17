"""横断インフラ（キャッシュ等）。業務サービスではない。"""

from app.infrastructure.cache import market_data_cache, setting_cache

__all__ = ["market_data_cache", "setting_cache"]
