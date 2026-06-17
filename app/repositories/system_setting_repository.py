"""SystemSetting テーブルのデータアクセスを担当するリポジトリ。"""

from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.system_setting import SystemSetting
from app.repositories.base import BaseRepository


class SystemSettingRepository(BaseRepository):
    """SystemSetting テーブルのデータアクセス。"""

    _model_class: ClassVar[type] = SystemSetting

    def __init__(self, db: Session) -> None:
        """SystemSetting リポジトリを初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        super().__init__(db)

    def get_latest(self) -> SystemSetting:
        """最新の SystemSetting を1件取得。存在しなければデフォルト値で新規作成。

        Returns:
            最新の SystemSetting（未存在時はデフォルト値で新規作成した行）。
        """
        # updated_at 降順で最新1件を取得
        setting = self.db.query(SystemSetting).order_by(SystemSetting.updated_at.desc()).first()
        if setting is None:
            # 初回アクセス時はデフォルト値で行を作成
            setting = SystemSetting()
            self.db.add(setting)
            self.db.commit()
            self.db.refresh(setting)
        return setting
