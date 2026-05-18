"""バックテストサービス。過去データに対する戦略のシミュレーション実行とパフォーマンス評価。"""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from app.core.config import Settings
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile
from app.services.signal_service import evaluate_sma_crossover


@dataclass
class BacktestRequest:
    """バックテスト実行リクエスト。"""

    symbol: str
    strategy_type: str = "sma_crossover"
    short_window: int = 5
    long_window: int = 20
    initial_capital: float = 10000.0
    ktype: str = "K_DAY"


@dataclass
class BacktestResult:
    """バックテスト結果。"""

    symbol: str
    strategy_type: str
    strategy_params: dict
    start_date: str
    end_date: str
    initial_capital: float
    final_capital: float
    total_return_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    profit_factor: float
    max_drawdown_pct: float
    avg_return_per_trade: float
    equity_curve: list[dict[str, object]] = field(default_factory=list)


@dataclass
class BacktestCompareResult:
    """複数戦略の比較結果。"""

    symbol: str
    ktype: str
    results: list[BacktestResult]


class BacktestService:
    """バックテストの実行と戦略比較を担当するサービス。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
        profile = TradingProfile.create(client, settings)
        self.broker = BrokerService(client, profile)

    def run(self, req: BacktestRequest) -> BacktestResult:
        """指定された戦略パラメータでバックテストを実行する。

        Args:
            req: バックテストパラメータ。

        Returns:
            パフォーマンス指標を含む BacktestResult。
        """
        # 1. 過去データ取得
        candles = self._fetch_candles(req.symbol, req.ktype)
        if len(candles) < req.long_window + 10:
            return self._empty_result(req, f"Insufficient data: {len(candles)} candles.")

        prices = [c["close"] for c in candles]
        dates = [c.get("time_key", "") for c in candles]

        # 2. シグナル評価と取引シミュレーション
        trades, equity = self._simulate(req, prices, dates)

        # 3. 指標計算
        return self._compute_metrics(req, prices, dates, trades, equity)

    def compare(
        self,
        symbol: str,
        strategy_type: str = "sma_crossover",
        short_windows: list[int] | None = None,
        long_windows: list[int] | None = None,
        ktype: str = "K_DAY",
    ) -> BacktestCompareResult:
        """複数のパラメータ組み合わせでバックテストを実行し比較する。

        Args:
            symbol: 銘柄コード。
            strategy_type: 戦略種別。
            short_windows: 試行する短期 MA 期間のリスト。
            long_windows: 試行する長期 MA 期間のリスト。
            ktype: ローソク足種別。

        Returns:
            全組み合わせの結果を含む BacktestCompareResult。
        """
        short_windows = short_windows or [5, 10, 20]
        long_windows = long_windows or [20, 40, 60]

        results: list[BacktestResult] = []
        for sw in short_windows:
            for lw in long_windows:
                if sw >= lw:
                    continue
                req = BacktestRequest(
                    symbol=symbol,
                    strategy_type=strategy_type,
                    short_window=sw,
                    long_window=lw,
                    ktype=ktype,
                )
                results.append(self.run(req))

        results.sort(key=lambda r: r.total_return_pct, reverse=True)
        return BacktestCompareResult(symbol=symbol, ktype=ktype, results=results)

    # ------------------------------------------------------------------
    # private
    # ------------------------------------------------------------------

    def _fetch_candles(self, symbol: str, ktype: str) -> list[dict]:
        """過去ローソク足を取得する。"""
        result = self.broker.get_market_candles(symbol=symbol, ktype=ktype, count=500)
        if result.status != "ok":
            return []
        return list(reversed(result.rows))  # 時系列順（古い→新しい）

    def _simulate(
        self, req: BacktestRequest, prices: list[float], dates: list[str],
    ) -> tuple[list[dict], list[float]]:
        """価格系列に対して戦略シグナルを評価し、取引をシミュレーションする。

        Returns:
            (trades, equity_curve) のタプル。
        """
        capital = req.initial_capital
        position_qty: int = 0
        entry_price: float = 0.0
        entry_date: str = ""
        trades: list[dict] = []
        equity: list[float] = []

        min_data = req.long_window + 10
        for i in range(min_data, len(prices)):
            # シグナル評価（i 番目までのデータで）
            window_prices = prices[:i + 1]
            signal = evaluate_sma_crossover(
                symbol=req.symbol,
                prices=window_prices,
                strategy_name=req.strategy_type,
                short_window=req.short_window,
                long_window=req.long_window,
            )
            current_price = prices[i]
            current_date = dates[i] if i < len(dates) else ""

            if signal.signal == "BUY" and position_qty == 0:
                # 買いシグナル → エントリー
                position_qty = int(capital / current_price)
                if position_qty > 0:
                    entry_price = current_price
                    entry_date = current_date
                    capital -= position_qty * current_price

            elif signal.signal == "SELL" and position_qty > 0:
                # 売りシグナル → 決済
                pnl = (current_price - entry_price) * position_qty
                capital += position_qty * current_price
                trades.append({
                    "entry_price": round(entry_price, 2),
                    "exit_price": round(current_price, 2),
                    "qty": position_qty,
                    "pnl": round(pnl, 2),
                    "pnl_pct": round((current_price - entry_price) / entry_price * 100, 2),
                    "entry_date": entry_date,
                    "exit_date": current_date,
                })
                position_qty = 0
                entry_price = 0.0

            # エクイティカーブ
            equity.append(capital + position_qty * current_price)

        # 未決済ポジションがあれば最終価格で決済
        if position_qty > 0:
            final_price = prices[-1]
            pnl = (final_price - entry_price) * position_qty
            capital += position_qty * final_price
            trades.append({
                "entry_price": round(entry_price, 2),
                "exit_price": round(final_price, 2),
                "qty": position_qty,
                "pnl": round(pnl, 2),
                "pnl_pct": round((final_price - entry_price) / entry_price * 100, 2),
                "entry_date": entry_date,
                "exit_date": dates[-1] if dates else "",
            })

        return trades, equity

    def _compute_metrics(
        self, req: BacktestRequest,
        prices: list[float],
        dates: list[str],
        trades: list[dict],
        equity: list[float],
    ) -> BacktestResult:
        """取引履歴からパフォーマンス指標を計算する。"""
        final_capital = equity[-1] if equity else req.initial_capital
        total_return = (final_capital - req.initial_capital) / req.initial_capital * 100

        wins = [t for t in trades if t["pnl"] > 0]
        losses = [t for t in trades if t["pnl"] <= 0]
        win_rate = len(wins) / len(trades) * 100 if trades else 0.0

        total_profit = sum(t["pnl"] for t in wins) if wins else 0.0
        total_loss = abs(sum(t["pnl"] for t in losses)) if losses else 0.0
        profit_factor = total_profit / total_loss if total_loss > 0 else float("inf") if total_profit > 0 else 0.0

        max_drawdown = self._compute_max_drawdown(equity, req.initial_capital)
        avg_return = sum(t["pnl"] for t in trades) / len(trades) if trades else 0.0

        # エクイティカーブサンプル（全点は多いので最大50点に間引く）
        step = max(1, len(equity) // 50) if equity else 1
        sampled = [
            {"date": str(dates[min(i, len(dates) - 1)]), "equity": round(equity[i], 2)}
            for i in range(0, len(equity), step)
        ]

        return BacktestResult(
            symbol=req.symbol,
            strategy_type=req.strategy_type,
            strategy_params={"short_window": req.short_window, "long_window": req.long_window},
            start_date=str(dates[req.long_window + 10]) if len(dates) > req.long_window + 10 else "",
            end_date=str(dates[-1]) if dates else "",
            initial_capital=round(req.initial_capital, 2),
            final_capital=round(final_capital, 2),
            total_return_pct=round(total_return, 2),
            total_trades=len(trades),
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate=round(win_rate, 2),
            profit_factor=round(profit_factor, 2) if profit_factor != float("inf") else 999.99,
            max_drawdown_pct=round(max_drawdown, 2),
            avg_return_per_trade=round(avg_return, 2),
            equity_curve=sampled,
        )

    @staticmethod
    def _compute_max_drawdown(equity: list[float], initial_capital: float) -> float:
        """最大ドローダウン（%）を計算する。"""
        if not equity:
            return 0.0
        peak = initial_capital
        max_dd = 0.0
        for e in equity:
            if e > peak:
                peak = e
            dd = (peak - e) / peak * 100
            if dd > max_dd:
                max_dd = dd
        return max_dd

    @staticmethod
    def _empty_result(req: BacktestRequest, message: str) -> BacktestResult:
        """データ不足時の空結果を返す。"""
        return BacktestResult(
            symbol=req.symbol,
            strategy_type=req.strategy_type,
            strategy_params={"short_window": req.short_window, "long_window": req.long_window},
            start_date="", end_date="",
            initial_capital=req.initial_capital,
            final_capital=req.initial_capital,
            total_return_pct=0.0,
            total_trades=0, winning_trades=0, losing_trades=0,
            win_rate=0.0, profit_factor=0.0,
            max_drawdown_pct=0.0, avg_return_per_trade=0.0,
        )
