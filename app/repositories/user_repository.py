from typing import ClassVar

from app.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    """User テーブルのデータアクセスを担当するリポジトリ。

    BaseRepository の共通 CRUD（get_all, get_by_id, create, update, delete）を継承する。
    """

    _model_class: ClassVar[type] = User
