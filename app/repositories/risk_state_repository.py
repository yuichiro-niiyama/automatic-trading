from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.risk_state import RiskState
from app.repositories.base import BaseRepository


class RiskStateRepository(BaseRepository):
    """RiskState テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = RiskState

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_current(self) -> RiskState:
        """最新の RiskState を取得する。存在しなければデフォルト値で新規作成する。

        Returns:
            現在の RiskState。
        """
        state = self.db.query(RiskState).order_by(RiskState.updated_at.desc()).first()
        if state is None:
            state = RiskState(emergency_stop_active=False)
            self.db.add(state)
            self.db.commit()
            self.db.refresh(state)
        return state
