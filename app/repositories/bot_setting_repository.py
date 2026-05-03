from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.bot_setting import BotSetting
from app.repositories.base import BaseRepository


class BotSettingRepository(BaseRepository):
    """BotSetting テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = BotSetting

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_latest(self) -> BotSetting:
        """最新の BotSetting を1件取得する。存在しなければデフォルト値で新規作成する。

        Returns:
            最新の BotSetting。
        """
        setting = self.db.query(BotSetting).order_by(BotSetting.updated_at.desc()).first()
        if setting is None:
            setting = BotSetting()
            self.db.add(setting)
            self.db.commit()
            self.db.refresh(setting)
        return setting
