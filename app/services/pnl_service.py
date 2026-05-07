"""日次損益集計サービス。実現損益＋含み損益の計算と日次サマリを担当する。"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.daily_pnl import DailyPnl
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.daily_pnl_repository import DailyPnlRepository
from app.schemas.pnl import DailyPnlResponse, PnlSummaryResponse, SymbolPerformance
from app.services.broker_service import BrokerService


class PnlService:
    """日次損益の集計・取得を担当するサービス。trading_mode 別に独立集計する。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        bot_setting = BotSettingRepository(db).get_latest()
        self.trading_mode = bot_setting.trading_mode
        self.repo = DailyPnlRepository(db, trading_mode=self.trading_mode)

    def _get_base_capital(self) -> Decimal:
        """Bot設定から基準元本を取得する。未設定の場合はデフォルト。"""
        try:
            setting = BotSettingRepository(self.db).get_latest()
            if setting and setting.base_capital is not None and setting.base_capital > 0:
                return setting.base_capital
        except Exception:
            pass
        return Decimal("1000000.00")
    def _fetch_account_data(self) -> tuple[Decimal | None, Decimal | None]:
        """moomoo 口座情報から総資産と口座成長額を取得する。

        Returns:
            (total_assets, account_growth) のタプル。取得失敗時は (None, None)。
        """
        try:
            broker = BrokerService(self.settings, trading_mode=self.trading_mode)
            account = broker.get_account_information()
            if account.status == "ok" and account.funds:
                funds = account.funds[0]
                raw = funds.get("total_assets")
                if raw is not None:
                    total_assets = Decimal(str(raw))
                    growth = total_assets - self._get_base_capital()
                    return total_assets, growth
        except Exception:
            pass
        return None, None

    def compute_today(self) -> DailyPnlResponse:
        """本日の実現損益＋含み損益を計算して返す。DailyPnl テーブルにも反映する。

        取引日は ET 4:00 〜 翌4:00（プレマーケット開始）を区切りとする。

        Returns:
            DailyPnlResponse。
        """
        today = self._market_today()
        realized = self._compute_realized_pl()
        unrealized = self._compute_unrealized_pl()
        total = realized + unrealized

        # 本日の取引数・勝敗
        day_start = self._market_day_start()
        day_orders = self._get_filled_sell_orders(day_start)
        day_trades = len(day_orders)
        day_wins = sum(1 for o in day_orders if o.filled_price and o.price and o.filled_price > o.price)

        total_assets, account_growth = self._fetch_account_data()

        pnl = DailyPnl(
            date=today,
            realized_pl=realized,
            unrealized_pl=unrealized,
            total_pl=total,
            total_assets=total_assets,
            total_trades=day_trades,
            winning_trades=day_wins,
        )
        self.repo.upsert(pnl)

        # 前日比
        prev = self.repo.get_by_date(today - timedelta(days=1))
        prev_assets = prev.total_assets if prev else None
        day_change = total_assets - prev_assets if (total_assets is not None and prev_assets is not None) else None

        # 実現損益（moomoo口座ベース）= 損益合計 - 評価損益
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
            prev_day_assets=prev_assets,
            day_change=day_change,
        )

    def compute_for_date(self, target: date) -> DailyPnlResponse:
        """指定取引日の実現損益＋含み損益を計算して返す。

        取引日は ET 4:00 〜 翌4:00 を区切りとする。

        Args:
            target: 取得したい取引日付（ET基準）。

        Returns:
            DailyPnlResponse。
        """
        from datetime import datetime

        # 指定日の取引: target 4:00 ET 〜 target+1 4:00 ET
        offset = self._et_offset_hours()
        day_start = datetime(target.year, target.month, target.day, 4 + offset, tzinfo=timezone.utc)
        day_end = day_start + timedelta(days=1)

        filled = self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= day_start,
            Order.updated_at < day_end,
            Order.side == "SELL",
            Order.trading_mode == self.trading_mode,
        ).all()

        realized = Decimal("0")
        for o in filled:
            if o.filled_price is not None and o.price is not None and o.filled_qty > 0:
                realized += (o.filled_price - o.price) * o.filled_qty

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

        Args:
            days: 取得する日数。

        Returns:
            DailyPnlResponse のリスト（日付降順）。
        """
        records = self.repo.get_all()[:days]
        return [
            DailyPnlResponse(
                date=r.date,
                realized_pl=r.realized_pl,
                unrealized_pl=r.unrealized_pl,
                total_pl=r.total_pl,
                total_trades=r.total_trades if r.total_trades else 0,
                winning_trades=r.winning_trades if r.winning_trades else 0,
                total_assets=r.total_assets,
            )
            for r in records
        ]

    def get_summary(self, period: str = "all") -> PnlSummaryResponse:
        """指定期間の損益サマリと銘柄別・戦略別パフォーマンスを返す。

        Args:
            period: 集計期間。week / month / all。

        Returns:
            PnlSummaryResponse。
        """
        start = self._period_start(period)
        filled = self._get_filled_sell_orders(start)
        realized_pl, trades = self._analyze_trades(filled)
        unrealized_pl = self._compute_unrealized_pl()

        total_assets, account_growth = self._fetch_account_data()
        realized_account = (account_growth - unrealized_pl) if account_growth is not None else None
        by_sym = self._group_by_symbol(trades)
        total_wins = sum(s.winning_trades for s in by_sym)
        total_trades_count = sum(s.total_trades for s in by_sym)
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
            by_strategy=self._group_by_strategy(trades),
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    # 米国市場の取引日: プレマーケット開始(4:00 ET) 〜 アフターマーケット終了(20:00 ET)
    # サマータイム: 3月第2日曜〜11月第1日曜は EDT(UTC-4), それ以外は EST(UTC-5)
    PRE_MARKET_OPEN_ET = 4 * 60       # 4:00 ET
    AFTER_HOURS_CLOSE_ET = 20 * 60    # 20:00 ET

    @classmethod
    def _et_now(cls) -> datetime:
        """米国東部時間の現在日時を返す（サマータイム考慮）。"""
        from zoneinfo import ZoneInfo
        return datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))

    @classmethod
    def _et_offset_hours(cls) -> int:
        """米国東部時間のUTCオフセット時間を返す（EDT=4, EST=5）。"""
        return cls._et_now().utcoffset().total_seconds() // 3600

    @classmethod
    def _market_day_start(cls) -> datetime:
        """直近の取引日開始（ET 4:00）をUTCで返す。"""
        et = cls._et_now()
        offset = cls._et_offset_hours()
        today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
        if et < today_start_et:
            today_start_et -= timedelta(days=1)
        return (today_start_et + timedelta(hours=offset)).replace(tzinfo=timezone.utc)

    @classmethod
    def _market_today(cls) -> date:
        """現在時刻の取引日付（ET基準）を返す。

        4:00 ET を区切りとし、それ以前は前営業日扱い。

        Returns:
            現在時刻に対応する取引日付。
        """
        et = cls._et_now()
        if et.hour < 4:
            return (et - timedelta(days=1)).date()
        return et.date()

    @classmethod
    def _period_start(cls, period: str) -> datetime:
        """期間に応じた開始日時を返す（ET 4:00基準）。

        Args:
            period: 集計期間。"week" / "month" / "all"。

        Returns:
            ET 4:00基準の開始日時（UTC）。
        """
        today_cutoff = cls._market_day_start()
        if period == "week":
            return today_cutoff - timedelta(days=7)
        if period == "month":
            return today_cutoff - timedelta(days=30)
        return datetime(2000, 1, 1, tzinfo=timezone.utc)

    def _get_filled_sell_orders(self, start: datetime) -> list[Order]:
        """指定日時以降の FILLED 売り注文を取得する。

        Args:
            start: 検索開始日時（UTC）。

        Returns:
            該当する Order のリスト。
        """
        return self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= start,
            Order.side == "SELL",
            Order.trading_mode == self.trading_mode,
        ).all()

    def _analyze_trades(self, orders: list[Order]) -> tuple[Decimal, list[Order]]:
        """注文リストから実現損益を計算し、損益計算可能な注文のみを抽出する。

        Args:
            orders: FILLED 売り注文のリスト。

        Returns:
            (実現損益合計, filled_price と price が有効な注文のリスト) のタプル。
        """
        pl = Decimal("0")
        valid: list[Order] = []
        for o in orders:
            if o.filled_price is not None and o.price is not None and o.filled_qty > 0:
                pl += (o.filled_price - o.price) * o.filled_qty
                valid.append(o)
        return pl, valid

    @staticmethod
    def _group_by_symbol(orders: list[Order]) -> list[SymbolPerformance]:
        """注文を銘柄別に集計する。損益 = (filled_price - price) × filled_qty。

        Args:
            orders: 損益計算可能な FILLED 売り注文のリスト。

        Returns:
            銘柄別パフォーマンス指標のリスト。
        """
        groups: dict[str, list[Order]] = {}
        for o in orders:
            groups.setdefault(o.symbol, []).append(o)

        result: list[SymbolPerformance] = []
        for symbol, sym_orders in sorted(groups.items()):
            wins = sum(1 for o in sym_orders if o.filled_price and o.price and o.filled_price > o.price)
            losses = sum(1 for o in sym_orders if o.filled_price and o.price and o.filled_price <= o.price)
            total = wins + losses
            realized = sum(
                ((o.filled_price - o.price) * o.filled_qty if o.filled_price and o.price else Decimal("0"))
                for o in sym_orders
            )
            result.append(SymbolPerformance(
                symbol=symbol,
                total_trades=total,
                winning_trades=wins,
                losing_trades=losses,
                win_rate=Decimal(str(round(wins / total, 4))) if total > 0 else Decimal("0"),
                total_realized_pl=realized,
                avg_profit_per_trade=(realized / total) if total > 0 else Decimal("0"),
            ))
        return result

    @staticmethod
    def _group_by_strategy(orders: list[Order]) -> list[dict]:
        """注文を戦略別に集計する。

        Args:
            orders: 損益計算可能な FILLED 売り注文のリスト。

        Returns:
            戦略別パフォーマンス指標の辞書リスト（戦略名でソート済み）。
        """
        groups: dict[str, list[Order]] = {}
        for o in orders:
            key = o.strategy_name or "unknown"
            groups.setdefault(key, []).append(o)

        result: list[dict] = []
        for strategy, strat_orders in sorted(groups.items()):
            realized = sum(
                ((o.filled_price - o.price) * o.filled_qty if o.filled_price and o.price else Decimal("0"))
                for o in strat_orders
            )
            wins = sum(1 for o in strat_orders if o.filled_price and o.price and o.filled_price > o.price)
            total = len(strat_orders)
            result.append({
                "strategy_name": strategy,
                "total_trades": total,
                "winning_trades": wins,
                "win_rate": round(wins / total, 4) if total > 0 else 0,
                "total_realized_pl": realized,
            })
        return result

    def _compute_realized_pl(self) -> Decimal:
        """本取引日に約定した売り注文から実現損益を計算する。

        取引日は ET 4:00 区切り。

        Returns:
            本取引日の実現損益合計。
        """
        today_start = self._market_day_start()
        filled = self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= today_start,
            Order.side == "SELL",
            Order.trading_mode == self.trading_mode,
        ).all()

        pl = Decimal("0")
        for o in filled:
            if o.filled_price is not None and o.price is not None and o.price > 0:
                pl += (o.filled_price - o.price) * o.filled_qty
        return pl

    def _compute_unrealized_pl(self) -> Decimal:
        """moomoo のポジション一覧から含み損益を計算する（現在価格ベース）。

        moomoo の position_list_query を正とし、ローカルDBの paper_positions は参照しない。

        Returns:
            全保有ポジションの含み損益合計。
        """
        broker = BrokerService(self.settings, trading_mode=self.trading_mode)
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return Decimal("0")

        pos_map: dict[str, dict] = {}
        for bp in broker_resp.positions:
            sym = str(bp.get("code", ""))
            qty = int(bp.get("qty", 0) or 0)
            nominal = float(bp.get("nominal_price", 0) or 0)
            if qty != 0 and sym and nominal > 0:
                pos_map[sym] = {"qty": qty, "cost": Decimal(str(bp.get("cost_price", 0) or 0)), "price": Decimal(str(nominal))}

        if not pos_map:
            return Decimal("0")

        pl = Decimal("0")
        for sym, pos in pos_map.items():
            pl += (pos["price"] - pos["cost"]) * pos["qty"]
        return pl
