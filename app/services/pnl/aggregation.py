"""銘柄別損益集計。PnlService.get_summary の by_symbol 生成を担当する。"""

from decimal import Decimal

from app.schemas.pnl import SymbolPerformance


def group_by_symbol(trades: list[dict[str, object]]) -> list[SymbolPerformance]:
    """クローズ取引を銘柄別に集計する。

    Args:
        trades: collect_closed_trades が返す {"symbol", "realized_pl"} のリスト。

    Returns:
        銘柄コード昇順の SymbolPerformance リスト。
    """
    # 銘柄ごとにクローズ取引を束ねる（symbol 欠損行は無視）
    groups: dict[str, list[dict[str, object]]] = {}
    for t in trades:
        symbol = str(t.get("symbol", ""))
        if not symbol:
            continue
        groups.setdefault(symbol, []).append(t)

    result: list[SymbolPerformance] = []
    for symbol, sym_trades in sorted(groups.items()):
        # 勝ち = 実現損益が正、それ以外（0含む）は負け扱い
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
