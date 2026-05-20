"""システム設定を保持するテーブル。証券会社・市場・通貨などの接続設定を管理する。"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SystemSetting(Base):
    """システム設定テーブル。証券会社接続、取引市場、通貨、許可注文種別を管理する。

    bot_settings と分離され、    絶対に変更されないわけではないが変更頻度の低い
    インフラ/接続系の設定を集約する。未設定時はコード内デフォルトにフォールバック。
    """

    __tablename__ = "system_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trading_mode: Mapped[str] = mapped_column(
        String(10), nullable=False, default="paper",
        comment="取引モード（paper/live）。空文字の場合は環境変数にフォールバック"
    )
    security_firm: Mapped[str] = mapped_column(
        String(20), nullable=False, default="",
        comment="証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック"
    )
    market: Mapped[str] = mapped_column(
        String(10), nullable=False, default="",
        comment="取引市場（US/JP等）。空文字の場合は環境変数にフォールバック"
    )
    currency: Mapped[str] = mapped_column(
        String(10), nullable=False, default="",
        comment="通貨（USD/JPY等）。空文字の場合は security_firm から自動判定"
    )
    allowed_order_types: Mapped[str] = mapped_column(
        String(50), nullable=False, default="",
        comment="許可注文種別（カンマ区切り）。空文字の場合は環境変数にフォールバック"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
