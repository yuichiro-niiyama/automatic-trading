"""デイトレプロ設定でフィルタを最適化する。

- VWAP（逆張り）: volume_multiplier=1.0、max_atr_pct=3.0、trend_window=0（無効）
- ORB（順張り）: volume_multiplier=1.0、max_atr_pct=3.0、trend_window=50
"""
from __future__ import annotations

import os
import sys

sys.path.append(os.getcwd())

from app.core.database import SessionLocal, ensure_session_factory
from app.models.strategy_config import StrategyConfig
from app.services.cache_service import setting_cache

FILTER_SETTINGS = {
    "vwap_reversion": {"volume_multiplier": 1.0, "max_atr_pct": 3.0, "trend_window": 0},
    "orb_breakout":   {"volume_multiplier": 1.0, "max_atr_pct": 3.0, "trend_window": 50},
}


def main() -> None:
    ensure_session_factory()
    db = SessionLocal()
    try:
        strategies = db.query(StrategyConfig).filter(StrategyConfig.enabled.is_(True)).all()
        for st in strategies:
            override = FILTER_SETTINGS.get(st.strategy_type)
            if override is None:
                print(f"Skip [{st.name}]: no override defined for type={st.strategy_type}")
                continue
            params = dict(st.parameters)
            params.update(override)
            st.parameters = params
            print(f"Updated [{st.name}]: {params}")

        db.commit()
        setting_cache.invalidate("strategies_enabled")
        print("Done. Cache invalidated.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
