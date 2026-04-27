from sqlalchemy.orm import Session

from app.models.bot_setting import BotSetting


class BotSettingRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_latest(self) -> BotSetting | None:
        return self.db.query(BotSetting).order_by(BotSetting.updated_at.desc()).first()
