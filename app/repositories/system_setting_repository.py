"""SystemSetting テーブルのデータアクセスを担当するリポジトリ。"""

from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.system_setting import SystemSetting
from app.repositories.base import BaseRepository


class SystemSettingRepository(BaseRepository):
    """SystemSetting テーブルのデータアクセス。"""

    _model_class: ClassVar[type] = SystemSetting

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_latest(self) -> SystemSetting:
        """最新の SystemSetting を1件取得。存在しなければデフォルト値で新規作成。"""
        setting = self.db.query(SystemSetting).order_by(SystemSetting.updated_at.desc()).first()
        if setting is None:
            setting = SystemSetting()
            self.db.add(setting)
            self.db.commit()
            self.db.refresh(setting)
        return setting
