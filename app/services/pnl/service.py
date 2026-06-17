"""日次損益集計サービス。実現損益＋含み損益の計算と日次サマリを担当する。"""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.pnl import DailyPnlResponse, PnlSummaryResponse, SymbolPerformance
from app.services.pnl import aggregation, market_time
from app.services.pnl.position_pl import PnlPositionCalculator
from app.services.pnl.realized_pl import PnlRealizedCalculator


class PnlService:
    """日次損益の集計・取得を担当するサービス。trading_mode 別に独立集計する。"""

    # 米国市場の取引日: プレマーケット開始(4:00 ET) 〜 アフターマーケット終了(20:00 ET)
    PRE_MARKET_OPEN_ET = 4 * 60
    AFTER_HOURS_CLOSE_ET = 20 * 60

    def __init__(self, db: Session, settings: Settings) -> None:
        """Args:
            db: SQLAlchemy セッション。
            settings: OpenD 接続先などアプリケーション設定。
        """
        self.db = db
        self.settings = settings
        # trading_mode は損益集計のスコープ判定に使用
        system_setting = SystemSettingRepository(db).get_latest()
        self.trading_mode = system_setting.trading_mode
        self._system_setting = system_setting
        self._realized = PnlRealizedCalculator(self)
        self._position = PnlPositionCalculator(self)

    def _make_broker(self):
        """TradingProfile を使用して BrokerGateway を生成する。

        Returns:
            BrokerGateway インスタンス。
        """
        return BrokerFactory.create(self.settings, db_system=self._system_setting)

    def compute_today(self) -> DailyPnlResponse:
        """本日の実現損益＋含み損益を計算して返す。

        取引日は ET 4:00 〜 翌4:00（プレマーケット開始）を区切りとする。

        Returns:
            DailyPnlResponse。
        """
        today = self._market_today()
        # 口座スナップショット（総資産・当日増減）を取得
        total_assets, account_growth, _account_unrealized = self._fetch_account_snapshot()

        # 本取引日のクローズ取引から実現損益を再構築
        day_closed_trades = self._collect_closed_trades_from_broker_orders(start_date=today)
        day_trades = len(day_closed_trades)
        day_wins = sum(1 for t in day_closed_trades if Decimal(str(t["realized_pl"])) > 0)
        realized = sum((Decimal(str(t["realized_pl"])) for t in day_closed_trades), Decimal("0"))

        # ポジション一覧から含み損益を算出（口座 API と突合）
        breakdown = self._compute_today_pl_breakdown_from_positions()
        unrealized = breakdown[1] if breakdown is not None else Decimal("0")
        total = realized + unrealized

        # 口座増減から逆算した実現損益（検証用）
        realized_account = (account_growth - unrealized) if account_growth is not None else None

        return DailyPnlResponse(
            date=today,
            realized_pl=realized,
            unrealized_pl=unrealized,
            total_pl=total,
            total_trades=day_trades,
            winning_trades=day_wins,
            total_assets=total_assets,
            account_growth=account_growth,
            realized_pl_account=realized_account,
        )

    def compute_for_date(self, target: date) -> DailyPnlResponse:
        """指定取引日の実現損益＋含み損益を moomoo 履歴から計算して返す。

        Args:
            target: 集計対象の取引日（ET 4:00 区切り）。

        Returns:
            DailyPnlResponse。
        """
        # 指定日のクローズ取引のみ抽出
        closed = self._collect_closed_trades_from_broker_orders(start_date=target, end_date=target)
        realized = sum((Decimal(str(t["realized_pl"])) for t in closed), Decimal("0"))
        # 含み損益は現在ポジションから算出（過去日は参考値）
        unrealized = self._compute_unrealized_pl()
        return DailyPnlResponse(
            date=target,
            realized_pl=realized,
            unrealized_pl=unrealized,
            total_pl=realized + unrealized,
        )

    def get_today(self) -> DailyPnlResponse:
        """本日の DailyPnl を返す。常に最新の損益を再計算する。

        Returns:
            DailyPnlResponse。
        """
        return self.compute_today()

    def get_history(self, days: int = 30) -> list[DailyPnlResponse]:
        """直近 n 日分の DailyPnl 履歴を返す。

        daily_pnls テーブルは削除されたため、履歴は空リストを返す。

        Args:
            days: 取得する日数。

        Returns:
            空リスト。
        """
        return []

    def get_summary(self, period: str = "all") -> PnlSummaryResponse:
        """指定期間の損益サマリと銘柄別パフォーマンスを返す。

        Args:
            period: 集計期間。week / month / all。

        Returns:
            PnlSummaryResponse。
        """
        start_date = self._period_start_date(period)
        # 期間内のクローズ取引から実現損益を集計
        closed_trades = self._collect_closed_trades_from_broker_orders(start_date=start_date)
        realized_pl = sum((Decimal(str(t["realized_pl"])) for t in closed_trades), Decimal("0"))
        total_trades_count = len(closed_trades)
        total_wins = sum(1 for t in closed_trades if Decimal(str(t["realized_pl"])) > 0)
        total_assets, account_growth, account_unrealized = self._fetch_account_snapshot()
        # 口座 API の含み損益を優先、なければポジションから算出
        unrealized_pl = account_unrealized if account_unrealized is not None else self._compute_unrealized_pl()
        realized_account = (account_growth - unrealized_pl) if account_growth is not None else None
        by_sym = self._group_by_symbol(closed_trades)
        overall_win_rate = Decimal(str(round(total_wins / total_trades_count, 4))) if total_trades_count > 0 else Decimal("0")
        return PnlSummaryResponse(
            period=period,
            realized_pl=realized_pl,
            unrealized_pl=unrealized_pl,
            total_pl=realized_pl + unrealized_pl,
            total_trades=total_trades_count,
            total_wins=total_wins,
            win_rate=overall_win_rate,
            total_assets=total_assets,
            account_growth=account_growth,
            realized_pl_account=realized_account,
            by_symbol=by_sym,
        )

    # ------------------------------------------------------------------
    # テスト互換・内部委譲
    # ------------------------------------------------------------------

    def _fetch_account_snapshot(self) -> tuple[Optional[Decimal], Optional[Decimal], Optional[Decimal]]:
        """口座スナップショット取得（PnlPositionCalculator へ委譲）。

        Returns:
            (total_assets, account_growth, account_unrealized) のタプル。
        """
        return self._position.fetch_account_snapshot()

    def _collect_closed_trades_from_broker_orders(
        self,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[dict[str, object]]:
        """moomoo 履歴からクローズ取引を収集（PnlRealizedCalculator へ委譲）。

        Args:
            start_date: 取引日の下限。
            end_date: 取引日の上限。

        Returns:
            {"symbol", "realized_pl"} のリスト。
        """
        return self._realized.collect_closed_trades(start_date=start_date, end_date=end_date)

    def _compute_realized_pl(self) -> Decimal:
        """本取引日の実現損益合計（PnlRealizedCalculator へ委譲）。

        Returns:
            実現損益合計。
        """
        return self._realized.compute_realized_for_today()

    def _compute_unrealized_pl(self) -> Decimal:
        """現在ポジションの含み損益（PnlPositionCalculator へ委譲）。

        Returns:
            含み損益合計。
        """
        return self._position.compute_unrealized_pl()

    def _compute_today_total_from_positions(self) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """ポジションから本日損益合計を算出（PnlPositionCalculator へ委譲）。

        Returns:
            (total_pl, unrealized_pl) のタプル。取得失敗時は (None, None)。
        """
        return self._position.compute_today_total_from_positions()

    def _compute_today_pl_breakdown_from_positions(
        self,
    ) -> Optional[tuple[Decimal, Decimal, Decimal]]:
        """ポジションから本日損益内訳を算出（PnlPositionCalculator へ委譲）。

        Returns:
            (realized, unrealized, total) のタプル。取得失敗時は None。
        """
        return self._position.compute_today_pl_breakdown_from_positions()

    @staticmethod
    def _group_by_symbol(trades: list[dict[str, object]]) -> list[SymbolPerformance]:
        """銘柄別パフォーマンス集計（aggregation へ委譲）。

        Args:
            trades: クローズ取引リスト。

        Returns:
            SymbolPerformance のリスト。
        """
        return aggregation.group_by_symbol(trades)

    @classmethod
    def _et_now(cls) -> datetime:
        """米国東部の現在日時（market_time へ委譲）。

        Returns:
            America/New_York タイムゾーン付き datetime。
        """
        return market_time.et_now()

    @classmethod
    def _market_day_start(cls) -> datetime:
        """直近取引日開始 UTC（market_time へ委譲）。

        Returns:
            ET 4:00 区切りの取引日開始（UTC）。
        """
        return market_time.market_day_start()

    @classmethod
    def _market_today(cls) -> date:
        """現在の取引日（market_time へ委譲）。

        Returns:
            ET 4:00 区切りの取引日付。
        """
        return market_time.market_today()

    @classmethod
    def _period_start(cls, period: str) -> datetime:
        """期間開始日時 UTC（market_time へ委譲）。

        Args:
            period: week / month / all。

        Returns:
            期間開始 datetime（UTC）。
        """
        return market_time.period_start(period)

    @classmethod
    def _period_start_date(cls, period: str) -> date:
        """期間開始取引日（market_time へ委譲）。

        Args:
            period: week / month / all。

        Returns:
            期間開始 date（ET 取引日）。
        """
        return market_time.period_start_date(period)

    @classmethod
    def _market_day_bounds(cls, target: date) -> tuple[datetime, datetime]:
        """指定取引日の境界 UTC（market_time へ委譲）。

        Args:
            target: 取引日（ET 基準）。

        Returns:
            (開始 UTC, 終了 UTC) のタプル。
        """
        return market_time.market_day_bounds(target)

    @classmethod
    def _parse_broker_et_time_to_utc(cls, value: str) -> Optional[datetime]:
        """moomoo ET 文字列を UTC に変換（market_time へ委譲）。

        Args:
            value: moomoo の時刻文字列。

        Returns:
            UTC datetime。パース失敗時は None。
        """
        return market_time.parse_broker_et_time_to_utc(value)

    @classmethod
    def _market_date_from_utc(cls, dt_utc: datetime) -> date:
        """UTC 時刻から取引日を算出（market_time へ委譲）。

        Args:
            dt_utc: 約定時刻（UTC）。

        Returns:
            ET 4:00 区切りの取引日。
        """
        return market_time.market_date_from_utc(dt_utc)
