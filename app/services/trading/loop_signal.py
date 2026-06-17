"""シグナルに基づく自動売買実行。TradingLoop から切り出した。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.schemas.order import OrderRequest
from app.services.trading import entry_attribution
from app.services.trading.order_sizing import resolve_order_qty
from app.services.trading.symbol_exposure_guard import SymbolExposureGuard

if TYPE_CHECKING:
    from app.services.trading.loop import TradingLoop

logger = logging.getLogger(__name__)


class TradingSignalExecutor:
    """1件のシグナルを評価し、必要なら注文を発行する。"""

    def __init__(self, loop: TradingLoop) -> None:
        """Args:
            loop: 親 TradingLoop（分単位の重複防止キーを保持）。
        """
        self._loop = loop

    def execute(
        self,
        symbol: str,
        result,
        order_params: dict,
        long_ok: bool,
        short_ok: bool,
        trading_svc,
        paper_eth_mode: bool = False,
        block_auto_entry: bool = False,
        *,
        positions_all: dict[str, SimpleNamespace],
        open_order_rows: list[dict],
        db,
        cooldown_minutes: int = 0,
        bot_setting=None,
        strategy_name: str = "",
        strategy_type: str = "",
    ) -> None:
        """シグナル評価結果に基づいて売買注文を実行する。

        BUY シグナル: ショート建玉があれば買戻し、なければロング新規。
        SELL シグナル: ロング建玉があれば売却、なければショート新規。

        Args:
            symbol: 対象銘柄。
            result: SignalService 評価結果（signal / latest_price / score 等）。
            order_params: 戦略のサイジングパラメータ。
            long_ok: ロングエントリー許可フラグ。
            short_ok: ショートエントリー許可フラグ。
            trading_svc: TradingService インスタンス。
            paper_eth_mode: 延長時間取引（ETH）の指値注文モード。
            block_auto_entry: True なら自動エントリーをスキップ。
            positions_all: サイクル内の建玉スナップショット（破壊的更新あり）。
            open_order_rows: 未決済注文行。
            db: SQLAlchemy セッション（クールダウン DB 参照用）。
            cooldown_minutes: 損切後クールダウン（分）。
            bot_setting: 銘柄予算サイジング用 Bot 設定。
            strategy_name: エントリー戦略名。
            strategy_type: 戦略タイプ。
        """
        guard = SymbolExposureGuard(trading_svc.analytics, trading_svc.broker)
        pos = positions_all.get(symbol)
        broker_qty = float(pos.qty) if pos is not None else guard._fetch_broker_qty(symbol)
        exp = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows)
        has_long = exp.has_long
        has_short = exp.has_short
        db_open_short = exp.open_short_lots
        db_open_long = exp.open_long_lots
        order_ctx = {
            "strategy_name": strategy_name or None,
            "strategy_type": strategy_type or None,
            "signal": result.signal,
        }

        # 分単位バケットが変わったら同一分の重複防止キーをリセット
        now = datetime.now(timezone.utc)
        minute_key = now.strftime("%Y%m%d%H%M")
        if minute_key != self._loop._placed_minute_bucket:
            self._loop._placed_minute_bucket = minute_key
            self._loop._placed_minute_keys.clear()

        order_type = "NORMAL" if paper_eth_mode else "MARKET"
        session = "ETH" if paper_eth_mode else None
        limit_price = float(result.latest_price) if (paper_eth_mode and result.latest_price and result.latest_price > 0) else None
        if paper_eth_mode and (limit_price is None or limit_price <= 0):
            logger.info("Skip ETH order due to missing latest_price: %s", symbol)
            return

        price_usd = float(result.latest_price or limit_price or 0)
        qty = resolve_order_qty(order_params, price_usd=price_usd, bot_setting=bot_setting)
        if qty <= 0 and result.signal in ("BUY", "SELL") and not has_long and not has_short:
            logger.info(
                "Skip auto %s: unresolved qty for %s (price=%s params=%s)",
                result.signal, symbol, price_usd, order_params,
            )
            return

        def _order(side: str, order_qty: float, position_intent: str):
            """TradingService 経由で注文を発行する内部ヘルパー。

            Args:
                side: BUY または SELL。
                order_qty: 注文数量。
                position_intent: 建玉意図（open_long / cover_short 等）。

            Returns:
                place_order の OrderResponse。
            """
            return trading_svc.place_order(
                OrderRequest(
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    limit_price=limit_price,
                    session=session,
                    qty=order_qty,
                    confirmed=True,
                    position_intent=position_intent,  # type: ignore[arg-type]
                    **order_ctx,
                )
            )

        def _mark_entry_placed() -> None:
            """買戻し後の同一分ロング新規を防ぐ。

            買戻し成功後にロング・ショート両方の分内キーを立て、
            同一分での誤った新規エントリーをブロックする。
            """
            self._loop._placed_minute_keys.add(f"auto_long_{symbol}_{minute_key}")
            self._loop._placed_minute_keys.add(f"auto_short_{symbol}_{minute_key}")

        if block_auto_entry and result.signal in {"BUY", "SELL"}:
            logger.info("Skip auto %s due to post-auto-close guard: %s", result.signal, symbol)
            return

        if result.signal == "BUY":
            blocked, reason = entry_attribution.is_entry_blocked(
                symbol,
                db=db,
                cooldown_minutes=cooldown_minutes,
                entry_side="BUY",
            )
            if blocked:
                logger.info("Skip auto BUY due to stop-loss cooldown: %s (%s)", symbol, reason)
                return

        if result.signal == "SELL" and short_ok and not has_long and not has_short:
            blocked, reason = entry_attribution.is_entry_blocked(
                symbol,
                db=db,
                cooldown_minutes=cooldown_minutes,
                entry_side="SELL",
            )
            if blocked:
                logger.info("Skip auto SHORT due to stop-loss cooldown: %s (%s)", symbol, reason)
                return

        def _should_place(action_key: str) -> bool:
            """同一分・同一アクションの二重発注を防ぐ。

            Args:
                action_key: auto_long / auto_cover 等のアクション識別子。

            Returns:
                発注してよい場合 True（キー登録済み）。既に登録済みなら False。
            """
            key = f"{action_key}_{symbol}_{minute_key}"
            if key in self._loop._placed_minute_keys:
                return False
            self._loop._placed_minute_keys.add(key)
            return True

        def _track_position(side: str, order_qty: float, resp) -> None:
            """約定後にローカルスナップショットとブローカー建玉を更新し、同一サイクル内の二重エントリーを防ぐ。

            Args:
                side: 発注 side。
                order_qty: 発注数量。
                resp: place_order の応答。
            """
            nonlocal broker_qty, has_long, has_short, db_open_short
            if resp.status not in {"PENDING", "PARTIAL", "FILLED"}:
                return
            filled = float(resp.filled_qty or order_qty or 0)
            if filled <= 0:
                return
            current_qty = broker_qty
            if side == "BUY":
                new_qty = current_qty + filled
            else:
                new_qty = current_qty - filled
            broker_qty = new_qty
            if abs(new_qty) < 1e-9:
                positions_all.pop(symbol, None)
            else:
                positions_all[symbol] = SimpleNamespace(symbol=symbol, qty=new_qty)
            # ローカル更新後にガードスナップショットを再取得
            refreshed = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows)
            has_long = refreshed.has_long
            has_short = refreshed.has_short
            db_open_short = refreshed.open_short_lots

        if result.signal == "BUY" and long_ok:
            if has_short:
                # ショート建玉あり: 買戻し（cover）を優先
                short_qty = abs(broker_qty) if broker_qty < 0 else db_open_short
                cover_qty = min(qty, short_qty)
                if cover_qty <= 0:
                    return
                if not _should_place("auto_cover"):
                    return
                resp = _order("BUY", cover_qty, "cover_short")
                _track_position("BUY", cover_qty, resp)
                _mark_entry_placed()
                logger.info(
                    "Auto %s COVER(SHORT) qty=%s status=%s: %s",
                    symbol, cover_qty, resp.status, resp.message,
                )
            elif not has_long:
                # フラット: ロング新規（サイクル内1回のみ）
                cycle_key = (symbol, "LONG")
                if cycle_key in self._loop._cycle_entry_keys:
                    logger.info("Skip auto LONG: already entered this cycle for %s", symbol)
                    return
                if not _should_place("auto_long"):
                    return
                resp = _order("BUY", qty, "open_long")
                if resp.status in {"PENDING", "PARTIAL", "FILLED"}:
                    self._loop._cycle_entry_keys.add(cycle_key)
                _track_position("BUY", qty, resp)
                logger.info(
                    "Auto %s LONG(BUY) qty=%s status=%s: %s",
                    symbol, qty, resp.status, resp.message,
                )

        elif result.signal == "SELL" and short_ok:
            if has_long:
                # ロング建玉あり: 売却決済
                long_qty = broker_qty if broker_qty > 0 else db_open_long
                sell_qty = min(qty, long_qty)
                if not _should_place("auto_sell"):
                    return
                resp = _order("SELL", sell_qty, "close_long")
                _track_position("SELL", sell_qty, resp)
                logger.info(
                    "Auto %s SELL(LONG) qty=%s status=%s: %s",
                    symbol, sell_qty, resp.status, resp.message,
                )
            elif not has_short:
                # フラット: ショート新規（サイクル内1回のみ）
                cycle_key = (symbol, "SHORT")
                if cycle_key in self._loop._cycle_entry_keys:
                    logger.info("Skip auto SHORT: already entered this cycle for %s", symbol)
                    return
                if not _should_place("auto_short"):
                    return
                resp = _order("SELL", qty, "open_short")
                if resp.status in {"PENDING", "PARTIAL", "FILLED"}:
                    self._loop._cycle_entry_keys.add(cycle_key)
                _track_position("SELL", qty, resp)
                logger.info(
                    "Auto %s SHORT(SELL) qty=%s status=%s: %s",
                    symbol, qty, resp.status, resp.message,
                )
