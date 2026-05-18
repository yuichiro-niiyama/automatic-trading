"""日次損益集計サービス。実現損益＋含み損益の計算と日次サマリを担当する。"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.daily_pnl import DailyPnl
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.repositories.daily_pnl_repository import DailyPnlRepository
from app.schemas.pnl import DailyPnlResponse, PnlRebuildResponse, PnlSummaryResponse, SymbolPerformance
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile


class PnlService:
    """日次損益の集計・取得を担当するサービス。trading_mode 別に独立集計する。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        system_setting = SystemSettingRepository(db).get_latest()
        self.trading_mode = system_setting.trading_mode
        self._system_setting = system_setting
        self.repo = DailyPnlRepository(db, trading_mode=self.trading_mode)

    def _make_broker(self) -> BrokerService:
        """TradingProfile を使用して BrokerService を生成する。"""
        client = MoomooClient(self.settings.moomoo_opend_host, self.settings.moomoo_opend_port)
        profile = TradingProfile.create(client, self.settings, db_system=self._system_setting)
        return BrokerService(client, profile)

    def _get_base_capital(self) -> Decimal:
        """Bot設定から基準元本を取得する。未設定の場合はデフォルト。"""
        try:
            setting = BotSettingRepository(self.db).get_latest()
            if setting and setting.base_capital is not None and setting.base_capital > 0:
                return setting.base_capital
        except Exception:
            pass
        return Decimal("1000000.00")
    def _fetch_account_snapshot(self) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
        """moomoo 口座情報から総資産・口座成長額・評価損益を同時取得する。

        Returns:
            (total_assets, account_growth, account_unrealized_pl) のタプル。
            取得失敗時は (None, None, None)。
        """
        try:
            broker = self._make_broker()
            account = broker.get_account_information()
            if account.status == "ok" and account.funds:
                funds = account.funds[0]
                raw = funds.get("total_assets")
                total_assets: Decimal | None = None
                if raw is not None:
                    try:
                        total_assets = Decimal(str(raw))
                    except Exception:
                        total_assets = None
                if total_assets is None:
                    try:
                        cash = Decimal(str(funds.get("available_cash") or funds.get("cash") or 0))
                        market_val = Decimal(str(funds.get("market_val") or 0))
                        total_assets = cash + market_val
                    except Exception:
                        total_assets = None
                growth = (total_assets - self._get_base_capital()) if total_assets is not None else None
                raw_unrealized = funds.get("unrealized_pl")
                try:
                    unrealized = Decimal(str(raw_unrealized)) if raw_unrealized is not None else None
                except Exception:
                    unrealized = None
                return total_assets, growth, unrealized
        except Exception:
            pass
        return None, None, None

    def compute_today(self, persist: bool = False) -> DailyPnlResponse:
        """本日の実現損益＋含み損益を計算して返す。

        取引日は ET 4:00 〜 翌4:00（プレマーケット開始）を区切りとする。

        Args:
            persist: True の場合のみ DailyPnl テーブルへ反映する。

        Returns:
            DailyPnlResponse。
        """
        today = self._market_today()
        total_assets, account_growth, _account_unrealized = self._fetch_account_snapshot()

        # moomoo paper の制約：
        #   - history_deal_list_query は paper では使えない（"Paper trading does not support deal data."）。
        #   - position_list_query は当日関わった全銘柄を返さず、一部しか含まれない場合がある。
        #   - accinfo_query の today_pl_val / unrealized_pl は paper では N/A を返す。
        # よって本日損益は moomoo 正式注文履歴を信頼源として WAC（加重平均原価）で再構築する。
        #
        # moomoo 整合の定義：
        #   実現損益(realized_pl)   = 履歴 WAC ベースの本日決済の実現損益（今日決済された全銘柄）
        #   評価損益(unrealized_pl) = 保有中ポジション(qty!=0) の today_pl_val 合計（保有中の今日の評価変動）
        #   本日損益(total_pl)     = realized + unrealized
        #     ↑ moomoo アプリ「評価損益 / 本日損益 / 前日比」と整合（今日決済済みの TSLA/NVDA 等も含まれる）
        # ダブルカウント防止のため、positions の qty==0（当日決済分）は加算しない。
        # こちらは履歴 WAC で既に算出されている。
        day_closed_trades = self._collect_closed_trades_from_broker_orders(start_date=today)
        day_trades = len(day_closed_trades)
        day_wins = sum(1 for t in day_closed_trades if Decimal(str(t["realized_pl"])) > 0)
        realized = sum((Decimal(str(t["realized_pl"])) for t in day_closed_trades), Decimal("0"))

        breakdown = self._compute_today_pl_breakdown_from_positions()
        # breakdown = (today_total, holdings_today_pl, closed_today_pl)
        unrealized = breakdown[1] if breakdown is not None else Decimal("0")
        total = realized + unrealized

        # 前日比表示に必要な前日資産は、persist=False でも参照する。
        prev = self.repo.get_latest_with_assets_before_date(today)
        prev_assets = prev.total_assets if prev else None
        day_change = total_assets - prev_assets if (total_assets is not None and prev_assets is not None) else None

        if persist:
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

            # 履歴保存モード時は当日レコードを更新するのみ。
            # 前日資産は上で取得済みのため再参照しない。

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
        day_start, day_end = self._market_day_bounds(target)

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
        return self.compute_today(persist=False)

    def get_history(self, days: int = 30) -> list[DailyPnlResponse]:
        """直近 n 日分の DailyPnl 履歴を返す。

        Args:
            days: 取得する日数。

        Returns:
            DailyPnlResponse のリスト（日付降順）。
        """
        records_desc = self.repo.get_all()[:days]
        if not records_desc:
            return []

        # 履歴表示では total_assets 欠損日を直近既知値で補間し、表示の連続性を保つ。
        records_asc = list(reversed(records_desc))
        last_assets: Decimal | None = None
        normalized: list[DailyPnlResponse] = []
        for r in records_asc:
            assets = r.total_assets if r.total_assets is not None else last_assets
            if assets is not None:
                last_assets = assets
            normalized.append(DailyPnlResponse(
                date=r.date,
                realized_pl=r.realized_pl,
                unrealized_pl=r.unrealized_pl,
                total_pl=r.total_pl,
                total_trades=r.total_trades if r.total_trades else 0,
                winning_trades=r.winning_trades if r.winning_trades else 0,
                total_assets=assets,
            ))
        return list(reversed(normalized))

    def get_summary(self, period: str = "all") -> PnlSummaryResponse:
        """指定期間の損益サマリと銘柄別・戦略別パフォーマンスを返す。

        Args:
            period: 集計期間。week / month / all。

        Returns:
            PnlSummaryResponse。
        """
        start_date = self._period_start_date(period)
        closed_trades = self._collect_closed_trades_from_broker_orders(start_date=start_date)
        realized_pl = sum((Decimal(str(t["realized_pl"])) for t in closed_trades), Decimal("0"))
        total_trades_count = len(closed_trades)
        total_wins = sum(1 for t in closed_trades if Decimal(str(t["realized_pl"])) > 0)
        total_assets, account_growth, account_unrealized = self._fetch_account_snapshot()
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
            by_strategy=self._group_by_strategy(closed_trades),
        )

    def rebuild_history(self, days: int = 30) -> PnlRebuildResponse:
        """moomoo 履歴注文を基準に日次損益履歴を再集計する。

        Args:
            days: 直近から再集計する日数。

        Returns:
            再集計結果。
        """
        broker = self._make_broker()
        resp = broker.get_orders(history=True)
        if resp.status != "ok":
            return PnlRebuildResponse(updated_days=0, message=f"Broker history fetch failed: {resp.message}")

        daily_stats = self._build_daily_realized_from_broker_orders(resp.orders)
        if not daily_stats:
            return PnlRebuildResponse(updated_days=0, message="No filled broker orders to rebuild.")

        target_days = sorted(daily_stats.keys(), reverse=True)[:days]
        target_day_set = set(target_days)

        updated = 0
        from_date = min(target_days) if target_days else None
        to_date = max(target_days) if target_days else None
        for day in target_days:
            stats = daily_stats.get(day, {})
            realized = stats.get("realized", Decimal("0"))
            trades = int(stats.get("total_trades", 0))
            wins = int(stats.get("winning_trades", 0))

            record = self.repo.get_by_date(day)
            if record is None:
                record = DailyPnl(
                    date=day,
                    trading_mode=self.trading_mode,
                    realized_pl=realized,
                    unrealized_pl=Decimal("0"),
                    total_pl=realized,
                    total_trades=trades,
                    winning_trades=wins,
                )
                self.db.add(record)
            else:
                # moomoo は過去日の「評価損益のみ」を提供しない。
                # rebuild は moomoo 履歴注文（実現損益・取引数・勝敗）を信頼源とし、
                # 過去日の評価損益は 0 に統一する（不確実なスナップショットを残さない）。
                record.realized_pl = realized
                record.unrealized_pl = Decimal("0")
                record.total_pl = realized
                record.total_trades = trades
                record.winning_trades = wins
            updated += 1

        # 指定範囲外は触らない（過去の手動補正を破壊しない）
        _ = target_day_set
        self.db.commit()
        return PnlRebuildResponse(
            updated_days=updated,
            from_date=from_date,
            to_date=to_date,
            message="Daily pnl history rebuilt from broker order history.",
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
    def _market_day_start(cls) -> datetime:
        """直近の取引日開始（ET 4:00）をUTCで返す。"""
        et = cls._et_now()
        today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
        if et < today_start_et:
            today_start_et -= timedelta(days=1)
        return today_start_et.astimezone(timezone.utc)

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

    @classmethod
    def _period_start_date(cls, period: str) -> date:
        """期間に応じた開始日付（ET取引日）を返す。"""
        today = cls._market_today()
        if period == "week":
            return today - timedelta(days=6)
        if period == "month":
            return today - timedelta(days=29)
        return date(2000, 1, 1)

    @classmethod
    def _market_day_bounds(cls, target: date) -> tuple[datetime, datetime]:
        """指定取引日のET 4:00開始・翌日4:00終了をUTCで返す。

        Args:
            target: 取引日（ET基準）。

        Returns:
            (開始UTC, 終了UTC)。
        """
        from zoneinfo import ZoneInfo

        start_et = datetime(
            target.year,
            target.month,
            target.day,
            4,
            0,
            0,
            tzinfo=ZoneInfo("America/New_York"),
        )
        end_et = start_et + timedelta(days=1)
        return start_et.astimezone(timezone.utc), end_et.astimezone(timezone.utc)

    def _get_filled_orders(self, start: datetime) -> list[Order]:
        """指定日時以降の FILLED 注文を取得する。

        Args:
            start: 検索開始日時（UTC）。

        Returns:
            該当する Order のリスト。
        """
        return self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= start,
            Order.trading_mode == self.trading_mode,
        ).order_by(Order.updated_at.asc(), Order.created_at.asc()).all()

    def _collect_closed_trades(self, orders: list[Order]) -> list[dict[str, object]]:
        """約定注文からクローズ取引単位の損益を抽出する。

        Args:
            orders: FILLED 注文のリスト（BUY/SELL 両方）。

        Returns:
            クローズ取引情報のリスト。
        """
        position_qty: dict[str, int] = {}
        position_avg: dict[str, Decimal] = {}
        closed: list[dict[str, object]] = []

        for o in orders:
            qty = int(o.filled_qty or 0)
            if qty <= 0:
                continue
            if o.side not in {"BUY", "SELL"}:
                continue

            exec_price = o.filled_price or o.price or o.limit_price
            if exec_price is None or exec_price <= 0:
                continue
            price = Decimal(str(exec_price))

            symbol = o.symbol
            current_qty = int(position_qty.get(symbol, 0))
            current_avg = position_avg.get(symbol, Decimal("0"))
            remaining = qty

            if o.side == "BUY":
                if current_qty < 0:
                    close_qty = min(abs(current_qty), remaining)
                    realized = (current_avg - price) * close_qty
                    closed.append({
                        "symbol": symbol,
                        "strategy_name": o.strategy_name or "unknown",
                        "realized_pl": realized,
                    })
                    current_qty += close_qty
                    remaining -= close_qty
                if remaining > 0:
                    if current_qty > 0:
                        total_cost = current_avg * current_qty + price * remaining
                        current_qty += remaining
                        current_avg = total_cost / current_qty
                    else:
                        current_qty = remaining
                        current_avg = price
            else:  # SELL
                if current_qty > 0:
                    close_qty = min(current_qty, remaining)
                    realized = (price - current_avg) * close_qty
                    closed.append({
                        "symbol": symbol,
                        "strategy_name": o.strategy_name or "unknown",
                        "realized_pl": realized,
                    })
                    current_qty -= close_qty
                    remaining -= close_qty
                if remaining > 0:
                    if current_qty < 0:
                        total_cost = current_avg * abs(current_qty) + price * remaining
                        current_qty -= remaining
                        current_avg = total_cost / abs(current_qty)
                    else:
                        current_qty = -remaining
                        current_avg = price

            if current_qty == 0:
                current_avg = Decimal("0")
            position_qty[symbol] = current_qty
            position_avg[symbol] = current_avg

        return closed

    @staticmethod
    def _group_by_symbol(trades: list[dict[str, object]]) -> list[SymbolPerformance]:
        """クローズ取引を銘柄別に集計する。"""

        groups: dict[str, list[dict[str, object]]] = {}
        for t in trades:
            symbol = str(t.get("symbol", ""))
            if not symbol:
                continue
            groups.setdefault(symbol, []).append(t)

        result: list[SymbolPerformance] = []
        for symbol, sym_trades in sorted(groups.items()):
            wins = sum(1 for t in sym_trades if Decimal(str(t.get("realized_pl", 0))) > 0)
            losses = sum(1 for t in sym_trades if Decimal(str(t.get("realized_pl", 0))) <= 0)
            total = wins + losses
            realized = sum((Decimal(str(t.get("realized_pl", 0))) for t in sym_trades), Decimal("0"))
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
    def _group_by_strategy(trades: list[dict[str, object]]) -> list[dict]:
        """クローズ取引を戦略別に集計する。"""
        groups: dict[str, list[dict[str, object]]] = {}
        for t in trades:
            key = str(t.get("strategy_name") or "unknown")
            groups.setdefault(key, []).append(t)

        result: list[dict] = []
        for strategy, strat_trades in sorted(groups.items()):
            realized = sum((Decimal(str(t.get("realized_pl", 0))) for t in strat_trades), Decimal("0"))
            wins = sum(1 for t in strat_trades if Decimal(str(t.get("realized_pl", 0))) > 0)
            total = len(strat_trades)
            result.append({
                "strategy_name": strategy,
                "total_trades": total,
                "winning_trades": wins,
                "win_rate": round(wins / total, 4) if total > 0 else 0,
                "total_realized_pl": realized,
            })
        return result

    def _compute_realized_pl(self) -> Decimal:
        """本取引日の実現損益を moomoo 正式履歴から計算する。

        Returns:
            本取引日の実現損益合計。
        """
        today = self._market_today()
        closed = self._collect_closed_trades_from_broker_orders(start_date=today, end_date=today)
        return sum((Decimal(str(t["realized_pl"])) for t in closed), Decimal("0"))

    def _collect_closed_trades_from_broker_orders(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, object]]:
        """moomoo 正式注文履歴からクローズ取引を再構築する。

        Args:
            start_date: この取引日以降のクローズ取引のみ返す。None の場合は全期間。
            end_date: この取引日以前のクローズ取引のみ返す。None の場合は上限なし。

        Returns:
            クローズ取引情報のリスト。
        """
        broker = self._make_broker()
        resp = broker.get_orders(history=True)
        if resp.status != "ok":
            return []

        filtered: list[dict[str, object]] = []
        for row in resp.orders:
            status = str(row.get("order_status", ""))
            dealt_qty = int(float(row.get("dealt_qty", 0) or 0))
            dealt_price = Decimal(str(row.get("dealt_avg_price", 0) or 0))
            if "FILLED" not in status or dealt_qty <= 0 or dealt_price <= 0:
                continue
            updated_at = self._parse_broker_et_time_to_utc(str(row.get("updated_time", "")))
            if updated_at is None:
                continue
            filtered.append({
                "symbol": str(row.get("code", "")),
                "side": str(row.get("trd_side", "")).upper(),
                "qty": dealt_qty,
                "price": dealt_price,
                "updated_at": updated_at,
            })
        filtered.sort(key=lambda x: (x["updated_at"], x["symbol"]))

        position_qty: dict[str, int] = {}
        position_avg: dict[str, Decimal] = {}
        closed: list[dict[str, object]] = []
        for row in filtered:
            symbol = str(row["symbol"])
            side = str(row["side"])
            qty = int(row["qty"])
            price = Decimal(str(row["price"]))
            trade_date = self._market_date_from_utc(row["updated_at"])

            current_qty = int(position_qty.get(symbol, 0))
            current_avg = position_avg.get(symbol, Decimal("0"))
            remaining = qty

            if side == "BUY":
                if current_qty < 0:
                    close_qty = min(abs(current_qty), remaining)
                    realized = (current_avg - price) * close_qty
                    in_start = start_date is None or trade_date >= start_date
                    in_end = end_date is None or trade_date <= end_date
                    if in_start and in_end:
                        closed.append({"symbol": symbol, "strategy_name": "unknown", "realized_pl": realized})
                    current_qty += close_qty
                    remaining -= close_qty
                if remaining > 0:
                    if current_qty > 0:
                        total_cost = current_avg * current_qty + price * remaining
                        current_qty += remaining
                        current_avg = total_cost / current_qty
                    else:
                        current_qty = remaining
                        current_avg = price
            elif side == "SELL":
                if current_qty > 0:
                    close_qty = min(current_qty, remaining)
                    realized = (price - current_avg) * close_qty
                    in_start = start_date is None or trade_date >= start_date
                    in_end = end_date is None or trade_date <= end_date
                    if in_start and in_end:
                        closed.append({"symbol": symbol, "strategy_name": "unknown", "realized_pl": realized})
                    current_qty -= close_qty
                    remaining -= close_qty
                if remaining > 0:
                    if current_qty < 0:
                        total_cost = current_avg * abs(current_qty) + price * remaining
                        current_qty -= remaining
                        current_avg = total_cost / abs(current_qty)
                    else:
                        current_qty = -remaining
                        current_avg = price

            if current_qty == 0:
                current_avg = Decimal("0")
            position_qty[symbol] = current_qty
            position_avg[symbol] = current_avg

        return closed

    def _compute_unrealized_pl(self) -> Decimal:
        """moomoo のポジション一覧から含み損益を計算する（現在価格ベース）。

        moomoo の position_list_query を正とし、ローカルDBの paper_positions は参照しない。

        Returns:
            全保有ポジションの含み損益合計。
        """
        broker = self._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return Decimal("0")

        pl = Decimal("0")
        for bp in broker_resp.positions:
            qty = int(bp.get("qty", 0) or 0)
            if qty == 0:
                continue
            raw_unrealized = bp.get("unrealized_pl")
            if raw_unrealized is not None:
                try:
                    pl += Decimal(str(raw_unrealized))
                    continue
                except Exception:
                    # ブローカー値が "--" など数値変換不可の場合は再計算へフォールバック
                    pass
            nominal = float(bp.get("nominal_price", 0) or 0)
            if nominal <= 0:
                continue
            cost = Decimal(str(bp.get("cost_price", 0) or 0))
            pl += (Decimal(str(nominal)) - cost) * qty
        return pl

    def _compute_today_total_from_positions(self) -> tuple[Decimal | None, Decimal | None]:
        """ポジション一覧から moomoo 日次損益合計と評価損益合計を返す。

        Returns:
            (today_pl_val 合計, pl_val 合計)。どちらも取得不可時は None。
        """
        broker = self._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return None, None

        today_total = Decimal("0")
        unrealized_total = Decimal("0")
        has_today = False
        has_unrealized = False
        for bp in broker_resp.positions:
            today_raw = bp.get("today_pl_val")
            if today_raw is not None:
                try:
                    today_total += Decimal(str(today_raw))
                    has_today = True
                except Exception:
                    pass

            pl_raw = bp.get("pl_val")
            if pl_raw is not None:
                try:
                    unrealized_total += Decimal(str(pl_raw))
                    has_unrealized = True
                    continue
                except Exception:
                    pass

        return (today_total if has_today else None, unrealized_total if has_unrealized else None)

    def _compute_today_pl_breakdown_from_positions(self) -> tuple[Decimal, Decimal, Decimal] | None:
        """moomoo positions の today_pl_val を qty 別に集計して返す。

        moomoo の `position_list_query` は当日関わったすべての銘柄を返す。
        - qty != 0: 保有中ポジション。today_pl_val = 当日の評価変動。
        - qty == 0: 当日に建てて当日に決済済みのポジション。today_pl_val = 当日の実現損益。
        合計（保有中 + 決済済み）が moomoo アプリ「前日比 / 本日損益」と一致する。

        Returns:
            (today_total, holdings_today_pl_val, closed_today_pl_val) の3タプル。
            - today_total: 全 today_pl_val 合計（moomoo「前日比」相当）
            - holdings_today_pl_val: qty != 0 のみの today_pl_val 合計（moomoo「評価損益」相当）
            - closed_today_pl_val: qty == 0 のみの today_pl_val 合計（moomoo「実現損益」相当）
            positions が空・取得失敗時は None。
        """
        broker = self._make_broker()
        broker_resp = broker.get_positions()
        if broker_resp.status != "ok" or not broker_resp.positions:
            return None

        today_total = Decimal("0")
        holdings_today = Decimal("0")
        closed_today = Decimal("0")
        for bp in broker_resp.positions:
            today_raw = bp.get("today_pl_val")
            if today_raw is None:
                continue
            try:
                v = Decimal(str(today_raw))
            except Exception:
                continue
            today_total += v
            try:
                qty = int(float(bp.get("qty", 0) or 0))
            except Exception:
                qty = 0
            if qty == 0:
                closed_today += v
            else:
                holdings_today += v
        return today_total, holdings_today, closed_today

    @classmethod
    def _parse_broker_et_time_to_utc(cls, value: str) -> datetime | None:
        """moomoo の ET 文字列時刻を UTC datetime に変換する。"""
        if not value:
            return None
        try:
            from zoneinfo import ZoneInfo

            et = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("America/New_York"))
            return et.astimezone(timezone.utc)
        except Exception:
            return None

    @classmethod
    def _market_date_from_utc(cls, dt_utc: datetime) -> date:
        """UTC 時刻から ET 4:00 区切りの取引日を返す。"""
        from zoneinfo import ZoneInfo

        et = dt_utc.astimezone(ZoneInfo("America/New_York"))
        if et.hour < 4:
            return (et - timedelta(days=1)).date()
        return et.date()

    @classmethod
    def _build_daily_realized_from_broker_orders(cls, rows: list[dict]) -> dict[date, dict[str, Decimal | int]]:
        """履歴注文行から日次の実現損益・勝敗を集計する。"""
        filtered: list[dict] = []
        for row in rows:
            status = str(row.get("order_status", ""))
            dealt_qty = int(float(row.get("dealt_qty", 0) or 0))
            dealt_price = Decimal(str(row.get("dealt_avg_price", 0) or 0))
            if "FILLED" not in status or dealt_qty <= 0 or dealt_price <= 0:
                continue
            updated_at = cls._parse_broker_et_time_to_utc(str(row.get("updated_time", "")))
            if updated_at is None:
                continue
            filtered.append({
                "symbol": str(row.get("code", "")),
                "side": str(row.get("trd_side", "")).upper(),
                "qty": dealt_qty,
                "price": dealt_price,
                "updated_at": updated_at,
            })
        filtered.sort(key=lambda x: (x["updated_at"], x["symbol"]))

        position_qty: dict[str, int] = {}
        position_avg: dict[str, Decimal] = {}
        daily: dict[date, dict[str, Decimal | int]] = {}

        def day_bucket(d: date) -> dict[str, Decimal | int]:
            if d not in daily:
                daily[d] = {"realized": Decimal("0"), "total_trades": 0, "winning_trades": 0}
            return daily[d]

        for row in filtered:
            symbol = str(row["symbol"])
            side = str(row["side"])
            qty = int(row["qty"])
            price = Decimal(str(row["price"]))
            trade_date = cls._market_date_from_utc(row["updated_at"])

            current_qty = int(position_qty.get(symbol, 0))
            current_avg = position_avg.get(symbol, Decimal("0"))
            close_qty = 0
            realized = Decimal("0")

            if side == "BUY":
                if current_qty < 0:
                    close_qty = min(abs(current_qty), qty)
                    realized += (current_avg - price) * close_qty
                    current_qty += close_qty
                    qty -= close_qty
                if qty > 0:
                    if current_qty > 0:
                        total_cost = current_avg * current_qty + price * qty
                        current_qty += qty
                        current_avg = total_cost / current_qty
                    else:
                        current_qty = qty
                        current_avg = price
            elif side == "SELL":
                if current_qty > 0:
                    close_qty = min(current_qty, qty)
                    realized += (price - current_avg) * close_qty
                    current_qty -= close_qty
                    qty -= close_qty
                if qty > 0:
                    if current_qty < 0:
                        total_cost = current_avg * abs(current_qty) + price * qty
                        current_qty -= qty
                        current_avg = total_cost / abs(current_qty)
                    else:
                        current_qty = -qty
                        current_avg = price

            if current_qty == 0:
                current_avg = Decimal("0")
            position_qty[symbol] = current_qty
            position_avg[symbol] = current_avg

            if close_qty > 0:
                bucket = day_bucket(trade_date)
                bucket["realized"] = Decimal(str(bucket["realized"])) + realized
                bucket["total_trades"] = int(bucket["total_trades"]) + 1
                if realized > 0:
                    bucket["winning_trades"] = int(bucket["winning_trades"]) + 1

        return daily
