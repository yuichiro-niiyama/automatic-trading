from datetime import datetime, timedelta
from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.order import Order
from app.repositories.base import BaseRepository


class OrderRepository(BaseRepository):
    """Order テーブルのデータアクセスを担当するリポジトリ。"""

    _model_class: ClassVar[type] = Order

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_all(self) -> list[Order]:
        """全注文を新しい順に取得する。"""
        return self.db.query(Order).order_by(Order.created_at.desc()).all()

    def get_pending_by_symbol(self, symbol: str, side: str) -> list[Order]:
        """指定銘柄・方向の未決済注文（PENDING）を取得する。

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY または SELL）。

        Returns:
            該当する未決済 Order のリスト。
        """
        return (
            self.db.query(Order)
            .filter(
                Order.symbol == symbol,
                Order.side == side,
                Order.status == "PENDING",
            )
            .all()
        )

    def get_open_orders(self) -> list[Order]:
        """全未決済注文を取得する。

        Returns:
            PENDING 状態の Order のリスト。
        """
        return self.db.query(Order).filter(Order.status == "PENDING").all()

    def find_by_broker_order_id(self, broker_order_id: str) -> Order | None:
        """ブローカーの注文IDで既存注文を検索する。

        Args:
            broker_order_id: moomoo 側の注文 ID。

        Returns:
            該当する Order、存在しない場合は None。
        """
        return self.db.query(Order).filter(Order.broker_order_id == broker_order_id).first()

    def find_by_idempotency_key(self, key: str) -> Order | None:
        """idempotency_key で既存注文を検索する。

        Args:
            key: 検索する idempotency_key。

        Returns:
            該当する Order、存在しない場合は None。
        """
        return self.db.query(Order).filter(Order.idempotency_key == key).first()

    def cancel_order(self, order: Order) -> Order:
        """注文をキャンセル（CANCELED 状態に更新）する。

        Args:
            order: キャンセルする Order。

        Returns:
            更新された Order。
        """
        order.status = "CANCELED"
        order.message = "Order canceled by user."
        self.db.commit()

    def delete_old_rejected(self, cutoff: datetime) -> int:
        """指定日時より古いREJECTED注文を削除する。

        Args:
            cutoff: この日時より古いREJECTED注文を削除。

        Returns:
            削除した件数。
        """
        count = self.db.query(Order).filter(
            Order.status == "REJECTED",
            Order.created_at < cutoff,
        ).delete()
        self.db.commit()
        return count

    def prune_local_cache(self, retain_days: int = 2) -> int:
        """ローカル注文キャッシュを間引き、テーブル肥大化を防ぐ。

        Args:
            retain_days: broker_order_id を持つ終端注文を保持する日数。

        Returns:
            削除件数。
        """
        cutoff = datetime.utcnow() - timedelta(days=max(retain_days, 0))
        count = self.db.query(Order).filter(
            Order.status.in_(("FILLED", "CANCELED", "REJECTED")),
            (
                (Order.broker_order_id.is_(None))
                | (Order.updated_at < cutoff)
            ),
        ).delete(synchronize_session=False)
        self.db.commit()
        return count
