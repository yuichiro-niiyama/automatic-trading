"""取引ループ向け設定キャッシュ。

毎サイクル DB から取得していた BotSetting / SystemSetting / 戦略セット等を
インメモリキャッシュし、設定更新 API で明示的に破棄することで DB 負荷を低減する。

## 使い方のルール（必須）

1. **ORM オブジェクトを put しない** — セッションをまたぐと DetachedInstanceError になる。
   必ず ``app.services.trading.cycle_settings`` のスナップショット関数を経由する。
2. **設定変更時は invalidate** — ``cycle_settings.CYCLE_SETTING_CACHE_KEYS`` 参照。
3. **TTL 既定 10 秒** — サイクル 10 秒と同程度。鮮度と DB 負荷のバランス。

ローソク足・株価は ``market_data_cache`` を使用（別用途）。
"""

import logging
import threading
import time
from typing import Optional, Any

logger = logging.getLogger(__name__)


class SettingCache:
    """スレッドセーフなシンプルインメモリキャッシュ。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[Any, float]] = {}

    def get(self, key: str, ttl: float = 10.0) -> Optional[Any]:
        """キャッシュから取得。TTL切れなら None を返す。

        Args:
            key: キャッシュキー。
            ttl: 有効期限（秒）。デフォルト10秒。

        Returns:
            キャッシュされた値、または存在しない/期限切れなら None。
        """
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            value, created_at = entry
            # TTL 超過エントリは削除してミス扱い
            if time.monotonic() - created_at > ttl:
                del self._store[key]
                return None
            return value

    def put(self, key: str, value: Any) -> None:
        """値をキャッシュに保存する。

        Args:
            key: キャッシュキー。
            value: 保存する値。
        """
        with self._lock:
            # monotonic 時刻を created_at として TTL 判定に使用
            self._store[key] = (value, time.monotonic())

    def invalidate(self, *keys: str) -> None:
        """指定キー（1つ以上）をキャッシュから削除する。キー未指定は全削除。

        Args:
            *keys: 削除対象キー。省略時は全キーをクリア。
        """
        with self._lock:
            if not keys:
                self._store.clear()
                logger.debug("Cache cleared (all keys)")
                return
            for key in keys:
                self._store.pop(key, None)
            logger.debug("Cache invalidated: %s", keys)

    def invalidate_prefix(self, prefix: str) -> None:
        """指定プレフィックスに一致する全キーを削除する。

        Args:
            prefix: キーの先頭一致文字列（例: "broker:"）。
        """
        with self._lock:
            keys_to_remove = [k for k in self._store if k.startswith(prefix)]
            for k in keys_to_remove:
                del self._store[k]
            if keys_to_remove:
                logger.debug("Cache invalidated by prefix '%s': %s", prefix, keys_to_remove)


# アプリ全体で共有するシングルトン
setting_cache = SettingCache()
market_data_cache = SettingCache()  # ローソク足・現在価格のキャッシュ
