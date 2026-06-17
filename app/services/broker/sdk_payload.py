"""moomoo SDK 戻り値の正規化とエラーメッセージ整形。BrokerService から切り出した純粋関数群。"""

import math
import socket
from typing import Any


def normalize_payload(value: Any) -> Any:
    """SDK の戻り値を JSON 互換の Python 標準型へ再帰的に変換する。

    pandas / numpy 型や NaN を API・フロントで扱える形に揃える。

    Args:
        value: SDK が返した任意の値。

    Returns:
        dict / list / str / int / float / None など JSON 化可能な値。
    """
    if isinstance(value, dict):
        return {str(key): normalize_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_payload(item) for item in value]
    # JSON には NaN がないため欠損は None にする
    if isinstance(value, float) and math.isnan(value):
        return None
    # numpy スカラーは .item() で Python 型に落とす
    if hasattr(value, "item"):
        return normalize_payload(value.item())
    return value


def dataframe_to_rows(data: Any) -> list[dict[str, Any]]:
    """SDK の DataFrame 風データを行 dict のリストへ変換する。

    Args:
        data: pandas DataFrame、dict、list、スカラーなど SDK 戻り値。

    Returns:
        1 行 = 1 dict のリスト。空のときは空リスト。
    """
    if hasattr(data, "to_dict"):
        return [normalize_payload(row) for row in data.to_dict(orient="records")]

    normalized = normalize_payload(data)
    if isinstance(normalized, list):
        return [row if isinstance(row, dict) else {"value": row} for row in normalized]
    if isinstance(normalized, dict):
        return [normalized]
    return [{"value": normalized}]


def build_sdk_error_message(action: str, exc: Exception) -> str:
    """SDK 呼び出し失敗時のメッセージを原因種別ごとに整形する。

    タイムアウト・接続拒否・切断を判別し、運用時の切り分けを容易にする。

    Args:
        action: 失敗した SDK アクション名（例: place_order）。
        exc: 発生した例外。

    Returns:
        原因分類を含むエラーメッセージ文字列。
    """
    detail = str(exc) or exc.__class__.__name__

    if isinstance(exc, (TimeoutError, socket.timeout)):
        return f"{action} failed: timeout while waiting for OpenD response. detail={detail}"

    if isinstance(exc, OSError):
        if getattr(exc, "errno", None) in {54, 61, 104, 111}:
            return f"{action} failed: OpenD connection was closed or refused. detail={detail}"
        return f"{action} failed: OpenD network error. detail={detail}"

    if isinstance(exc, ConnectionError):
        return f"{action} failed: OpenD connection error. detail={detail}"

    return f"{action} failed: {detail}"


def ensure_time_format(date_str: str, is_end: bool = False) -> str:
    """日付文字列に時刻部分がなければ補完する。

    moomoo SDK の履歴照会は ``YYYY-MM-DD HH:MM:SS`` 形式を要求する。

    Args:
        date_str: 日付または日時文字列。
        is_end: True のとき終日の末尾 23:59:59 を付与。

    Returns:
        時刻付きの日時文字列。
    """
    if ":" in date_str:
        return date_str
    time_suffix = "23:59:59" if is_end else "00:00:00"
    return f"{date_str.strip()} {time_suffix}"
