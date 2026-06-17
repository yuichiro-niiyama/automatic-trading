from typing import Optional, ClassVar

from sqlalchemy.orm import Session

from app.models.paper_position import PaperPosition
from app.repositories.base import BaseRepository


class PaperPositionRepository(BaseRepository):
    """paper_positions（auto_trade フラグ）のデータアクセス。"""

    _model_class: ClassVar[type] = PaperPosition

    def __init__(self, db: Session, trading_mode: str = "paper") -> None:
        """PaperPosition リポジトリを初期化する。

        Args:
            db: SQLAlchemy セッション。
            trading_mode: フィルタ対象の取引モード（paper / live）。
        """
        super().__init__(db)
        self.trading_mode = trading_mode

    def get_all(self) -> list[PaperPosition]:
        """全フラグ行を取得する（trading_mode でフィルタ）。

        Returns:
            指定 trading_mode の PaperPosition リスト（symbol 昇順）。
        """
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.trading_mode == self.trading_mode)
            .order_by(PaperPosition.symbol)
            .all()
        )

    def get_by_symbol(self, symbol: str) -> Optional[PaperPosition]:
        """指定銘柄のフラグ行を取得する。

        Args:
            symbol: 銘柄コード。

        Returns:
            該当する PaperPosition。存在しない場合は None。
        """
        return (
            self.db.query(PaperPosition)
            .filter(PaperPosition.symbol == symbol, PaperPosition.trading_mode == self.trading_mode)
            .first()
        )

    def ensure_symbol(self, symbol: str) -> PaperPosition:
        """銘柄フラグ行が無ければ作成する。

        Args:
            symbol: 銘柄コード。

        Returns:
            既存または新規作成した PaperPosition（auto_trade_enabled=True）。
        """
        pos = self.get_by_symbol(symbol)
        if pos is not None:
            return pos
        # 未登録銘柄は auto_trade 有効で新規行を作成
        pos = PaperPosition(symbol=symbol, trading_mode=self.trading_mode, auto_trade_enabled=True)
        self.db.add(pos)
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def set_auto_trade_enabled(self, symbol: str, enabled: bool) -> PaperPosition:
        """指定銘柄の自動売買フラグを更新する。

        Args:
            symbol: 銘柄コード。
            enabled: 自動売買を有効にする場合 True。

        Returns:
            更新または新規作成した PaperPosition。
        """
        pos = self.get_by_symbol(symbol)
        if pos is None:
            # 行が無ければ指定フラグで新規作成
            pos = PaperPosition(
                symbol=symbol,
                trading_mode=self.trading_mode,
                auto_trade_enabled=enabled,
            )
            self.db.add(pos)
        else:
            pos.auto_trade_enabled = enabled
        self.db.commit()
        self.db.refresh(pos)
        return pos

    def get_auto_trade_disabled_symbols(self) -> set[str]:
        """自動売買対象外の銘柄集合を返す。

        Returns:
            auto_trade_enabled=False の銘柄コード集合。
        """
        rows = (
            self.db.query(PaperPosition.symbol)
            .filter(
                PaperPosition.trading_mode == self.trading_mode,
                PaperPosition.auto_trade_enabled.is_(False),
            )
            .all()
        )
        # (symbol,) タプルのリストを set[str] に変換
        return {str(r[0]) for r in rows}
