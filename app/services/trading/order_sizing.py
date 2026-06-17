"""注文数量の決定（株数指定 or USD 金額指定）。

moomoo は金額指定注文 API を持たないため、USD 建て金額から株数へ換算して place_order する。
"""

from __future__ import annotations

import math
from typing import Optional, Any

ORDER_SIZING_PARAM_KEYS = frozenset({
    "qty",
    "order_notional_usd",
    "use_symbol_budget",
    "whole_shares_only",
})

MIN_ORDER_QTY = 0.001
QTY_DECIMAL_PLACES = 3

SizingSource = str  # "qty" | "notional_usd" | "symbol_budget"


def floor_qty(qty: float, *, decimals: int = QTY_DECIMAL_PLACES) -> float:
    """予算超過を避けるため、数量を切り捨てる。

    Args:
        qty: 元の数量。
        decimals: 小数点以下の桁数。

    Returns:
        切り捨て後の数量。0 以下なら 0.0。
    """
    if qty <= 0:
        return 0.0
    factor = 10**decimals
    return math.floor(qty * factor) / factor


def apply_whole_shares_only(
    qty: float,
    *,
    price_usd: float,
    notional_usd: Optional[float],
) -> float:
    """ペーパー等の整数株制約向け。予算内で切り捨て、1株未満なら購入可なら1株。

    Args:
        qty: 換算後の株数（小数可）。
        price_usd: 1株あたり価格（USD）。
        notional_usd: 投資予算（USD）。None の場合は 1株購入判定に使わない。

    Returns:
        整数株に調整した数量。
    """
    if qty <= 0:
        return 0.0
    whole = math.floor(qty)
    if whole >= 1:
        return float(whole)
    if notional_usd is not None and notional_usd >= price_usd:
        return 1.0
    return 0.0


def has_notional_sizing(parameters: dict[str, Any]) -> bool:
    """金額指定でサイズ決定するか。

    Args:
        parameters: 戦略パラメータ辞書。

    Returns:
        use_symbol_budget または order_notional_usd が指定されていれば True。
    """
    if parameters.get("use_symbol_budget"):
        return True
    if parameters.get("order_notional_usd") is not None:
        return True
    return False


def sizing_source(parameters: dict[str, Any]) -> SizingSource:
    """サイズ決定方法のラベルを返す。

    Args:
        parameters: 戦略パラメータ辞書。

    Returns:
        "symbol_budget" / "notional_usd" / "qty" のいずれか。
    """
    if parameters.get("use_symbol_budget"):
        return "symbol_budget"
    if parameters.get("order_notional_usd") is not None:
        return "notional_usd"
    if parameters.get("qty") is not None:
        return "qty"
    return "qty"


def format_sizing_label(parameters: dict[str, Any]) -> str:
    """UI 表示用のサイズ説明。

    Args:
        parameters: 戦略パラメータ辞書。

    Returns:
        人間可読なサイズ説明文字列。
    """
    src = sizing_source(parameters)
    if src == "symbol_budget":
        return "銘柄予算（元本×配分%）"
    if src == "notional_usd":
        return f"${parameters['order_notional_usd']:,.2f}"
    qty = parameters.get("qty")
    return f"{qty}株" if qty is not None else "-"


def parameters_from_order_request(
    *,
    qty: Optional[float] = None,
    order_notional_usd: Optional[float] = None,
    use_symbol_budget: bool = False,
) -> dict[str, Any]:
    """OrderRequest 相当のフィールドから sizing 用 parameters を構築する。

    Args:
        qty: 株数指定。
        order_notional_usd: USD 金額指定。
        use_symbol_budget: 銘柄予算モード。

    Returns:
        resolve_order_qty に渡せる parameters 辞書。
    """
    params: dict[str, Any] = {}
    if use_symbol_budget:
        params["use_symbol_budget"] = True
    if order_notional_usd is not None:
        params["order_notional_usd"] = order_notional_usd
    if qty is not None:
        params["qty"] = qty
    return params


def _notional_usd_from_params(
    parameters: dict[str, Any],
    bot_setting: Optional[Any],
) -> Optional[float]:
    """パラメータと Bot 設定から投資 USD 金額を算出する。

    Args:
        parameters: 戦略パラメータ辞書。
        bot_setting: base_capital / max_capital_per_symbol_pct を持つ Bot 設定。

    Returns:
        有効な USD 金額。算出不能時は None。
    """
    if "order_notional_usd" in parameters:
        usd = float(parameters["order_notional_usd"])
        if usd > 0:
            return usd
    # 銘柄予算モード: base_capital × max_capital_per_symbol_pct / 100
    if parameters.get("use_symbol_budget"):
        if bot_setting is None:
            return None
        base = float(bot_setting.base_capital or 0)
        pct = float(bot_setting.max_capital_per_symbol_pct or 0)
        if base <= 0 or pct <= 0:
            return None
        return base * pct / 100.0
    return None


def resolve_order_qty(
    parameters: dict[str, Any],
    *,
    price_usd: float,
    bot_setting: Optional[Any] = None,
) -> float:
    """戦略パラメータと株価から注文数量を決定する。

    優先順位:
    1. order_notional_usd / use_symbol_budget（USD）→ USD金額 ÷ 株価
    2. qty → 株数指定

    Args:
        parameters: strategy_configs.parameters。
        price_usd: 米国株の現在価格（USD）。
        bot_setting: use_symbol_budget 時の基準元本（USD）・配分%。

    Returns:
        注文株数（小数可）。価格不明・最小単位未満なら 0。
    """
    if price_usd <= 0:
        return 0.0

    # USD 金額指定 or 銘柄予算 or 株数指定の優先順で数量を決定
    notional_usd = _notional_usd_from_params(parameters, bot_setting)
    if notional_usd is not None and notional_usd > 0:
        qty = notional_usd / price_usd
    elif "qty" in parameters:
        qty = float(parameters["qty"])
    else:
        # パラメータ未指定時のフォールバック（レガシー互換）
        qty = 10.0

    qty = floor_qty(qty)
    # ペーパー口座等で整数株制約がある場合は切り捨て調整
    if parameters.get("whole_shares_only"):
        qty = apply_whole_shares_only(
            qty,
            price_usd=price_usd,
            notional_usd=notional_usd,
        )
    return qty if qty >= MIN_ORDER_QTY else 0.0


def resolve_order_qty_with_meta(
    parameters: dict[str, Any],
    *,
    price_usd: float,
    bot_setting: Optional[Any] = None,
) -> tuple[float, SizingSource, Optional[float]]:
    """株数とサイズ決定メタデータを返す。

    Args:
        parameters: 戦略パラメータ辞書。
        price_usd: 現在価格（USD）。
        bot_setting: 銘柄予算サイジング用 Bot 設定。

    Returns:
        (qty, sizing_source, order_notional_usd or None) のタプル。
    """
    src = sizing_source(parameters) if has_notional_sizing(parameters) else "qty"
    notional_usd = _notional_usd_from_params(parameters, bot_setting)
    # resolve_order_qty と同じロジックで株数とメタデータを一括返却
    qty = resolve_order_qty(
        parameters,
        price_usd=price_usd,
        bot_setting=bot_setting,
    )
    return qty, src, notional_usd
