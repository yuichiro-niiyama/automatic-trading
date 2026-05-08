from decimal import Decimal
from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.paper_position import PaperPosition
from app.repositories.base import BaseRepository


class PaperPositionRepository(BaseRepository):
    """PaperPosition テーブルのデータアクセスを担当するリポジトリ。

    trading_mode で紙取引/本番を分離して管理する。
    """

    _model_class: ClassVar[type] = PaperPosition

    def __init__(self, db: Session, trading_mode: str = "paper") -> None:
        super().__init__(db)
        self.trading_mode = trading_mode

    def get_all(self) -> list[PaperPosition]:
        """保有数量が非ゼロのポジションを全取得する（trading_mode でフィルタ）。"""
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.qty != 0, PaperPosition.trading_mode == self.trading_mode)
            .order_by(PaperPosition.symbol)
            .all()
        )

    def get_by_symbol(self, symbol: str) -> PaperPosition | None:
        """指定銘柄のポジションを取得する（trading_mode でフィルタ）。

        Args:
            symbol: 銘柄コード。

        Returns:
            該当する PaperPosition、存在しない場合は None。
        """
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.symbol == symbol, PaperPosition.trading_mode == self.trading_mode)
            .first()
        )

    def upsert(self, symbol: str, filled_qty: int, filled_price: Decimal) -> PaperPosition:
        """約定数量・価格でポジションを更新（存在しなければ新規作成）する。

        平均取得単価は移動平均で再計算される。信用買い（qty>0）と信用売り（qty<0）の
        両方に対応し、ポジション追加時は fill 価格を含め、削減時は平均取得単価を維持する。

        Args:
            symbol: 銘柄コード。
            filled_qty: 約定数量（買いは正、売りは負）。
            filled_price: 約定価格。

        Returns:
            更新または作成された PaperPosition。
        """
        pos = self.get_by_symbol(symbol)
        if pos is None or pos.qty == 0:
            if pos is None:
                pos = PaperPosition(
                    symbol=symbol, trading_mode=self.trading_mode,
                    qty=filled_qty, avg_cost_price=filled_price,
                )
                self.db.add(pos)
            else:
                pos.qty = filled_qty
                pos.avg_cost_price = filled_price
        else:
            # 同符号ならポジション追加（買い増し or 売り増し）、異符号なら削減（売却 or 買戻し）
            adding = (pos.qty > 0 and filled_qty > 0) or (pos.qty < 0 and filled_qty < 0)
            if adding:
                total_cost = pos.avg_cost_price * pos.qty + filled_price * filled_qty
            else:
                total_cost = pos.avg_cost_price * (pos.qty + filled_qty)
            pos.qty += filled_qty
            if pos.qty != 0:
                pos.avg_cost_price = total_cost / pos.qty
            else:
                pos.avg_cost_price = Decimal("0")
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def set_position(self, symbol: str, qty: int, avg_cost_price: Decimal) -> PaperPosition:
        """ブローカー同期用。ポジションを全量上書きする。

        upsert と異なり、増分計算ではなくブローカーの値をそのまま設定する。

        Args:
            symbol: 銘柄コード。
            qty: ブローカーから取得した保有数量（0 可）。
            avg_cost_price: ブローカーから取得した平均取得単価。

        Returns:
            更新された PaperPosition。
        """
        pos = self.get_by_symbol(symbol)
        if pos is None:
            pos = PaperPosition(
                symbol=symbol, trading_mode=self.trading_mode,
                qty=qty, avg_cost_price=avg_cost_price,
            )
            self.db.add(pos)
        else:
            pos.qty = qty
            pos.avg_cost_price = avg_cost_price
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def remove_position(self, symbol: str) -> PaperPosition | None:
        """ポジションをゼロクリアする。get_all() の対象外になる。

        Args:
            symbol: 銘柄コード。

        Returns:
            更新された PaperPosition。存在しない場合は None。
        """
        pos = self.get_by_symbol(symbol)
        if pos is None:
            return None
        pos.qty = 0
        pos.avg_cost_price = Decimal("0")
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def save(self, pos: PaperPosition) -> PaperPosition:
        """既存ポジションを保存する。

        Args:
            pos: 更新する PaperPosition オブジェクト。

        Returns:
            更新され DB に反映された PaperPosition。
        """
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def set_auto_trade_enabled(self, symbol: str, enabled: bool) -> PaperPosition:
        """指定銘柄ポジションの自動売買フラグを更新する。

        該当ポジションが DB に未登録の場合は qty=0 のレコードを作成して
        フラグだけ保持する。これにより moomoo 側に保有が無くても
        除外設定だけ事前に登録できる。

        Args:
            symbol: 銘柄コード。
            enabled: True で自動売買対象、False で除外する。

        Returns:
            更新された PaperPosition。
        """
        pos = self.get_by_symbol(symbol)
        if pos is None:
            pos = PaperPosition(
                symbol=symbol,
                trading_mode=self.trading_mode,
                qty=0,
                avg_cost_price=Decimal("0"),
                auto_trade_enabled=enabled,
            )
            self.db.add(pos)
        else:
            pos.auto_trade_enabled = enabled
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def get_auto_trade_disabled_symbols(self) -> set[str]:
        """自動売買対象外（auto_trade_enabled=False）の銘柄集合を取得する。

        取引ループ・リスク評価・ブローカー同期で「自動売買対象から除外する銘柄」
        を判定するために使用する。trading_mode でフィルタする。

        Returns:
            自動売買対象外の銘柄コードを格納したセット。
        """
        rows = (
            self.db.query(PaperPosition.symbol)
            .filter(
                PaperPosition.trading_mode == self.trading_mode,
                PaperPosition.auto_trade_enabled.is_(False),
            )
            .all()
        )
        return {str(r[0]) for r in rows}
