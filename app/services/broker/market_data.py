"""moomoo マーケットデータ取得。スナップショット・ローソク足・現在価格の SDK 呼び出しを担当する。"""

from datetime import date
from typing import Any, Callable, Optional

from app.core.trading_constants import BROKER_CURRENT_PRICE_CACHE_TTL_SEC
from app.schemas.broker import BrokerPositionsResponse
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse
from app.services.broker.sdk_payload import build_sdk_error_message, dataframe_to_rows
from app.infrastructure.cache import market_data_cache
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile

# 分足など当日イントラデイ向けの足種別（get_cur_kline を使う）
_INTRADAY_KLINE_TYPES = frozenset({"K_1M", "K_3M", "K_5M", "K_15M", "K_30M", "K_60M"})


def get_kline_type(sdk: Any, ktype: str) -> Any:
    """文字列の足種別を SDK の KLType 定数へ変換する。

    Args:
        sdk: moomoo SDK モジュール。
        ktype: 足種別文字列（例: K_1M）。

    Returns:
        SDK の KLType 定数。未定義時は K_1M。
    """
    normalized = ktype.upper()
    # 未定義の足種別は K_1M にフォールバック
    return getattr(sdk.KLType, normalized, sdk.KLType.K_1M)


class BrokerMarketData:
    """スナップショット・ローソク足・現在価格の取得ロジック（BrokerService から委譲される）。"""

    def __init__(self, client: MoomooClient, profile: TradingProfile) -> None:
        """Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル。

        Returns:
            None。
        """
        self.client = client
        self.profile = profile
        self._get_positions: Optional[Callable[[], BrokerPositionsResponse]] = None

    def bind_positions_fetcher(self, get_positions: Callable[[], BrokerPositionsResponse]) -> None:
        """現在価格取得でポジション評価額を参照するためのコールバックを登録する。

        BrokerService 初期化完了後に ``get_positions`` を渡す（循環参照回避）。

        Args:
            get_positions: ブローカーポジション一覧を返す関数。

        Returns:
            None。
        """
        self._get_positions = get_positions

    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """指定銘柄のマーケットスナップショットを取得する。

        Args:
            symbols: 銘柄コード一覧（例: US.AAPL）。

        Returns:
            MarketSnapshotResponse。失敗時は status=error。
        """
        host = self.client.host
        port = self.client.port

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                # プレマーケット・時間外の気配も含める
                try:
                    quote_ctx.subscribe(symbols, [sdk.SubType.QUOTE], extended_time=True)
                except Exception:
                    # 購読失敗はスナップショット取得を続行
                    pass
                ret, data = quote_ctx.get_market_snapshot(symbols)
        except Exception as exc:
            # quote_context 生成・接続失敗
            return MarketSnapshotResponse(
                status="error",
                symbols=symbols,
                rows=[],
                message=build_sdk_error_message("get_market_snapshot", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            # get_market_snapshot が RET_OK 以外
            return MarketSnapshotResponse(status="error", symbols=symbols, rows=[], message=str(data))

        rows = dataframe_to_rows(data)
        return MarketSnapshotResponse(status="ok", symbols=symbols, rows=rows, message="Market snapshot retrieved.")

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """銘柄ごとの現在価格を返す（moomoo アプリ表示と整合を優先）。

        1. 保有ポジションの nominal_price
        2. 未保有分はスナップショットの last_price / cur_price

        Args:
            symbols: 銘柄コード一覧。

        Returns:
            銘柄コード → 価格。取得不能時は空 dict。
        """
        if not symbols:
            # 空入力は即座に空 dict
            return {}

        cache_key = f"prices:{','.join(sorted(symbols))}"
        cached = market_data_cache.get(cache_key, ttl=BROKER_CURRENT_PRICE_CACHE_TTL_SEC)
        if cached is not None:
            # TTL 内のキャッシュヒット
            return cached

        result: dict[str, float] = {}
        target_symbols = set(symbols)

        # 建玉がある銘柄は position_list_query の評価用価格を優先（アプリと一致）
        if self._get_positions is not None:
            try:
                pos_resp = self._get_positions()
                if pos_resp.status == "ok":
                    for bp in pos_resp.positions:
                        sym = str(bp.get("code", ""))
                        if sym and sym in target_symbols:
                            price = float(bp.get("nominal_price", 0) or 0)
                            if price > 0:
                                result[sym] = price
            except Exception:
                # ポジション照会失敗はスナップショット補完へフォールバック
                pass

        # 未保有銘柄はスナップショットで補完
        missing = [s for s in target_symbols if s not in result]
        if missing:
            try:
                snap = self.get_market_snapshot(missing)
                if snap.status == "ok":
                    for row in snap.rows:
                        sym = str(row.get("code", ""))
                        price = float(
                            row.get("last_price") or row.get("cur_price") or row.get("nominal_price") or 0
                        )
                        if sym and price > 0:
                            result[sym] = price
            except Exception:
                # スナップショット補完失敗は result 空のまま
                pass

        if not result:
            # 全銘柄で価格取得不能
            return {}

        market_data_cache.put(cache_key, result)
        return result

    def get_market_candles(self, symbol: str, ktype: str, count: int) -> MarketCandlesResponse:
        """単一銘柄のローソク足を取得する（キャッシュ付き）。

        Args:
            symbol: 銘柄コード。
            ktype: 足種別。
            count: 取得本数。

        Returns:
            MarketCandlesResponse。
        """
        cache_key, ttl = self._candles_cache_key(symbol, ktype, count)
        cached = market_data_cache.get(cache_key, ttl=ttl)
        if cached is not None:
            # TTL 内のキャッシュヒット
            return cached

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                ret, rows, source = self._fetch_kline_rows(quote_ctx, sdk, symbol, ktype, count)
        except Exception as exc:
            # quote_context 生成・K 線取得例外
            return MarketCandlesResponse(
                status="error",
                symbol=symbol,
                ktype=ktype,
                count=count,
                rows=[],
                message=build_sdk_error_message("get_market_candles", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            # K 線取得が RET_OK 以外
            return MarketCandlesResponse(
                status="error", symbol=symbol, ktype=ktype, count=count, rows=[], message=source,
            )

        resp = MarketCandlesResponse(
            status="ok",
            symbol=symbol,
            ktype=ktype,
            count=count,
            rows=rows,
            message=f"Market candles retrieved via {source}.",
        )
        market_data_cache.put(cache_key, resp)
        return resp

    def get_market_candles_batch(
        self, requests: list[tuple[str, str, int]]
    ) -> list[MarketCandlesResponse]:
        """複数銘柄のローソク足を 1 つの quote_context で一括取得する。

        Args:
            requests: (symbol, ktype, count) のリスト。

        Returns:
            入力順に対応する MarketCandlesResponse のリスト。
        """
        if not requests:
            # 空リクエストは空リスト
            return []

        results: list[Optional[MarketCandlesResponse]] = [None] * len(requests)
        uncached: list[tuple[int, str, str, int, str, float]] = []

        # キャッシュヒット分を先に埋める
        for i, (symbol, ktype, count) in enumerate(requests):
            cache_key, ttl = self._candles_cache_key(symbol, ktype, count)
            cached = market_data_cache.get(cache_key, ttl=ttl)
            if cached is not None:
                results[i] = cached
            else:
                uncached.append((i, symbol, ktype, count, cache_key, ttl))

        if not uncached:
            # 全件キャッシュヒット
            return [r for r in results if r is not None]  # type: ignore[return-value]

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                # 分足は ktype 単位で subscribe をまとめてから get_cur_kline
                intraday_by_ktype: dict[str, list[str]] = {}
                for _idx, symbol, ktype, _count, _cache_key, _ttl in uncached:
                    if self._is_intraday_ktype(ktype):
                        intraday_by_ktype.setdefault(ktype, [])
                        if symbol not in intraday_by_ktype[ktype]:
                            intraday_by_ktype[ktype].append(symbol)
                for ktype, symbols in intraday_by_ktype.items():
                    self._subscribe_kline(quote_ctx, sdk, symbols, ktype)

                for idx, symbol, ktype, count, cache_key, ttl in uncached:
                    try:
                        ret, rows, detail = self._fetch_kline_rows(
                            quote_ctx, sdk, symbol, ktype, count,
                        )
                        if ret != getattr(sdk, "RET_OK", 0):
                            # 個別銘柄の K 線取得失敗
                            results[idx] = MarketCandlesResponse(
                                status="error", symbol=symbol, ktype=ktype,
                                count=count, rows=[], message=detail,
                            )
                            continue

                        resp = MarketCandlesResponse(
                            status="ok", symbol=symbol, ktype=ktype,
                            count=count, rows=rows,
                            message=f"Market candles retrieved via {detail}.",
                        )
                        market_data_cache.put(cache_key, resp)
                        results[idx] = resp
                    except Exception as exc:
                        results[idx] = MarketCandlesResponse(
                            status="error", symbol=symbol, ktype=ktype,
                            count=count, rows=[],
                            message=build_sdk_error_message("get_market_candles_batch", exc),
                        )
        except Exception as exc:
            # quote_context 全体の失敗時は未処理分を一括 error 化
            for idx, symbol, ktype, count, _cache_key, _ttl in uncached:
                if results[idx] is None:
                    results[idx] = MarketCandlesResponse(
                        status="error", symbol=symbol, ktype=ktype,
                        count=count, rows=[],
                        message=build_sdk_error_message("get_market_candles_batch", exc),
                    )

        return results

    @staticmethod
    def _is_intraday_ktype(ktype: str) -> bool:
        """分足などイントラデイ足かどうかを判定する。

        Args:
            ktype: 足種別文字列。

        Returns:
            イントラデイ足なら True。
        """
        return ktype.upper() in _INTRADAY_KLINE_TYPES

    @staticmethod
    def _get_sub_type(sdk: Any, ktype: str) -> Any:
        """足種別に対応する SubType 定数を返す。

        Args:
            sdk: moomoo SDK モジュール。
            ktype: 足種別文字列。

        Returns:
            SDK の SubType 定数。
        """
        normalized = ktype.upper()
        return getattr(sdk.SubType, normalized, sdk.SubType.K_1M)

    @staticmethod
    def _get_autype(sdk: Any) -> Any:
        """ローソク足の復権種別を返す。

        Args:
            sdk: moomoo SDK モジュール。

        Returns:
            AuType 定数。未対応 SDK は NONE。
        """
        return getattr(sdk.AuType, "QFQ", getattr(sdk.AuType, "NONE", None))

    def _subscribe_kline(self, quote_ctx: Any, sdk: Any, symbols: list[str], ktype: str) -> None:
        """get_cur_kline 前に銘柄を購読する（失敗は無視）。

        Args:
            quote_ctx: OpenQuoteContext。
            sdk: moomoo SDK モジュール。
            symbols: 購読対象銘柄。
            ktype: 足種別。
        """
        if not symbols:
            return
        try:
            quote_ctx.subscribe(symbols, [self._get_sub_type(sdk, ktype)], subscribe_push=False)
        except Exception:
            pass

    def _fetch_kline_rows(
        self,
        quote_ctx: Any,
        sdk: Any,
        symbol: str,
        ktype: str,
        count: int,
    ) -> tuple[int, list[dict], str]:
        """OpenD からローソク足行を取得する。

        分足は subscribe + get_cur_kline（paper で最新足を得るため）。
        日足以上は request_history_kline。

        Args:
            quote_ctx: OpenQuoteContext。
            sdk: moomoo SDK モジュール。
            symbol: 銘柄コード。
            ktype: 足種別。
            count: 取得本数。

        Returns:
            (ret_code, rows, source_label) のタプル。
        """
        if self._is_intraday_ktype(ktype):
            # 分足は subscribe + get_cur_kline（paper で最新足を得るため）
            self._subscribe_kline(quote_ctx, sdk, [symbol], ktype)
            kl = get_kline_type(sdk, ktype)
            ret, data = quote_ctx.get_cur_kline(
                code=symbol,
                num=count,
                ktype=kl,
                autype=self._get_autype(sdk),
            )
            if ret != getattr(sdk, "RET_OK", 0):
                # get_cur_kline が RET_OK 以外
                return ret, [], str(data)
            return ret, dataframe_to_rows(data), "get_cur_kline"

        # 日足以上は request_history_kline
        ret_payload = quote_ctx.request_history_kline(
            code=symbol,
            ktype=get_kline_type(sdk, ktype),
            max_count=count,
            extended_time=True,
        )
        if isinstance(ret_payload, tuple) and len(ret_payload) >= 2:
            ret = ret_payload[0]
            data = ret_payload[1]
        else:
            # 想定外の戻り値形式
            return -1, [], f"Unexpected response: {ret_payload}"
        if ret != getattr(sdk, "RET_OK", 0):
            # request_history_kline が RET_OK 以外
            return ret, [], str(data)
        return ret, dataframe_to_rows(data), "request_history_kline"

    @staticmethod
    def _candles_cache_key(symbol: str, ktype: str, count: int) -> tuple[str, float]:
        """ローソク足キャッシュのキーと TTL を返す。

        Args:
            symbol: 銘柄コード。
            ktype: 足種別。
            count: 取得本数。

        Returns:
            (cache_key, ttl_seconds) のタプル。
        """
        source = "cur" if ktype.upper() in _INTRADAY_KLINE_TYPES else "hist"
        day_suffix = f":{date.today().isoformat()}" if ktype == "K_DAY" else ""
        cache_key = f"candles:{source}:{symbol}:{ktype}:{count}{day_suffix}"
        # 日足は長め TTL、分足は短め TTL
        ttl = 3600.0 if ktype == "K_DAY" else 60.0
        return cache_key, ttl
