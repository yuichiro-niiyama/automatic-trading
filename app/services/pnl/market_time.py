"""米国株取引日（ET 4:00 区切り）の時刻ユーティリティ。

moomoo アプリの「本日損益」と揃えるため、日付の区切りは ET 4:00（プレマーケット開始）とする。
サマータイムは zoneinfo が自動判定する。
"""

from datetime import date, datetime, timedelta, timezone
from typing import Optional


def et_now() -> datetime:
    """米国東部時間の現在日時を返す（サマータイム考慮）。

    Returns:
        America/New_York タイムゾーン付き datetime。
    """
    from zoneinfo import ZoneInfo

    # UTC を基準に ET へ変換（DST は ZoneInfo が処理）
    return datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))


def market_day_start() -> datetime:
    """直近の取引日開始（ET 4:00）を UTC で返す。

    Returns:
        直近セッション開始の UTC datetime。
    """
    et = et_now()
    today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
    # 4:00 前はまだ「前取引日」セッション中なので、開始時刻を1日戻す
    if et < today_start_et:
        today_start_et -= timedelta(days=1)
    return today_start_et.astimezone(timezone.utc)


def market_today() -> date:
    """現在時刻の取引日付（ET 基準）を返す。4:00 ET 以前は前営業日。

    Returns:
        ET 4:00 区切りの取引日付。
    """
    et = et_now()
    if et.hour < 4:
        # 深夜〜早朝（4:00 ET 前）は前日の取引日に属する
        return (et - timedelta(days=1)).date()
    return et.date()


def period_start(period: str) -> datetime:
    """期間に応じた開始日時を返す（ET 4:00 基準・UTC）。

    Args:
        period: ``week`` / ``month`` / ``all``。

    Returns:
        期間開始の UTC datetime。
    """
    today_cutoff = market_day_start()
    if period == "week":
        return today_cutoff - timedelta(days=7)
    if period == "month":
        return today_cutoff - timedelta(days=30)
    # all: 実質全期間（固定の過去日時）
    return datetime(2000, 1, 1, tzinfo=timezone.utc)


def period_start_date(period: str) -> date:
    """期間に応じた開始日付（ET 取引日）を返す。

    Args:
        period: ``week`` / ``month`` / ``all``。

    Returns:
        期間に含める最古の取引日（今日を含む）。
    """
    today = market_today()
    if period == "week":
        # 今日を含めて7日分 → 6日前から
        return today - timedelta(days=6)
    if period == "month":
        # 今日を含めて30日分 → 29日前から
        return today - timedelta(days=29)
    return date(2000, 1, 1)


def market_day_bounds(target: date) -> tuple[datetime, datetime]:
    """指定取引日の ET 4:00 開始・翌日 4:00 終了を UTC で返す。

    Args:
        target: ET 基準の取引日。

    Returns:
        (開始 UTC, 終了 UTC)。終了は翌日 4:00 ET（半開区間の上限）。
    """
    from zoneinfo import ZoneInfo

    # 取引日 target の 4:00 ET をセッション開始とする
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


def parse_broker_et_time_to_utc(value: str) -> Optional[datetime]:
    """moomoo の ET 文字列時刻を UTC datetime に変換する。

    Args:
        value: ``YYYY-MM-DD HH:MM:SS.ffffff`` 形式（ET）。

    Returns:
        UTC datetime。空文字・パース不能時は None。
    """
    if not value:
        return None
    try:
        from zoneinfo import ZoneInfo

        # moomoo は "YYYY-MM-DD HH:MM:SS.ffffff" 形式で ET を返す
        et = datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=ZoneInfo("America/New_York"))
        return et.astimezone(timezone.utc)
    except Exception:
        # パース不能な値（空文字・"--" 等）は集計対象外
        return None


def market_date_from_utc(dt_utc: datetime) -> date:
    """UTC 時刻から ET 4:00 区切りの取引日を返す。

    Args:
        dt_utc: タイムゾーン付き UTC datetime。

    Returns:
        約定が属する取引日（ET 4:00 区切り）。
    """
    from zoneinfo import ZoneInfo

    et = dt_utc.astimezone(ZoneInfo("America/New_York"))
    if et.hour < 4:
        # 4:00 ET 前の約定は前取引日に計上
        return (et - timedelta(days=1)).date()
    return et.date()
