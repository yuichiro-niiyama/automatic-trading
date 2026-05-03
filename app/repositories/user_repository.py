from typing import ClassVar

from app.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    """User テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = User
