"""Bot 制御 API 用のリクエスト／レスポンススキーマ。"""

from decimal import Decimal

from typing import Optional

from pydantic import BaseModel, Field


class BotStatusResponse(BaseModel):
    """Bot の現在状態を表すレスポンス。"""

    trading_mode: str = Field(description="現在の取引モード。paper または live。", examples=["paper"])
    security_firm: str = Field(default="", description="証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック。", examples=["FUTUJP"])
    market: str = Field(default="", description="取引市場（US/JP等）。空文字の場合は環境変数にフォールバック。", examples=["US"])
    currency: str = Field(default="", description="通貨（USD/JPY等）。空文字の場合は security_firm から自動判定。", examples=["JPY"])
    emergency_stop_active: bool = Field(description="緊急停止が有効か。", examples=[False])
    emergency_stop_reason: Optional[str] = Field(description="緊急停止の理由。", examples=[None])
    daily_realized_pl: Decimal = Field(description="本日の実現損益（USD）。", examples=["123.45"])
    max_daily_loss: Decimal = Field(description="日次最大損失上限（USD）。", examples=["10.00"])
    stop_loss_pct: Decimal = Field(default=Decimal("0"), description="信用買いの損切ライン（%）。", examples=["5.00"])
    take_profit_pct: Decimal = Field(default=Decimal("0"), description="信用買いの利確ライン（%）。", examples=["10.00"])
    stop_loss_pct_short: Decimal = Field(default=Decimal("0"), description="信用売りの損切ライン（%）。", examples=["5.00"])
    take_profit_pct_short: Decimal = Field(default=Decimal("0"), description="信用売りの利確ライン（%）。", examples=["10.00"])
    max_positions: int = Field(default=0, description="同時保有ポジション数の上限。0 は無制限。", examples=[5])
    max_capital_per_symbol_pct: Decimal = Field(default=Decimal("0"), description="1銘柄あたり資金配分上限（対資産総額%）。0 は無制限。", examples=["20.00"])
    bot_enabled: bool = Field(description="Bot の自動運転が有効か。", examples=[False])
    long_enabled: bool = Field(default=True, description="信用買い（ロング）が有効か。", examples=[True])
    short_enabled: bool = Field(default=True, description="信用売り（ショート）が有効か。", examples=[True])
    loop_running: bool = Field(default=False, description="取引ループがバックグラウンドで実行中か。", examples=[False])
    auto_start_enabled: bool = Field(default=False, description="取引ループの自動開始/終了が有効か。", examples=[False])
    auto_start_time: Optional[str] = Field(default=None, description="自動開始時刻（JST, HH:MM形式）。", examples=["23:30"])
    auto_end_time: Optional[str] = Field(default=None, description="自動終了時刻（JST, HH:MM形式）。", examples=["06:00"])
    auto_close_before_end: bool = Field(default=True, description="自動終了前に全ポジションを決済するか。", examples=[True])
    auto_close_minutes: int = Field(default=5, description="自動終了の何分前にポジション決済するか。", examples=[5])
    base_capital: Decimal = Field(default=Decimal("1000000"), description="基準元本（USD）。運用資金上限。入金時に更新する。", examples=["320"])
    entry_cooldown_after_stop_loss_min: int = Field(
        default=45,
        description="損切後の同一銘柄再エントリー抑制（分）。0 で無効。",
        examples=[45],
        ge=0,
    )


class BotSettingsUpdateRequest(BaseModel):
    """Bot 設定の更新リクエスト。全フィールド省略可（指定された項目のみ更新）。"""

    max_daily_loss: Optional[Decimal] = Field(default=None, description="日次最大損失上限（USD）。", examples=["10.00"])
    stop_loss_pct: Optional[Decimal] = Field(default=None, description="信用買いの損切ライン（%）。", examples=["5.00"])
    take_profit_pct: Optional[Decimal] = Field(default=None, description="信用買いの利確ライン（%）。", examples=["10.00"])
    stop_loss_pct_short: Optional[Decimal] = Field(default=None, description="信用売りの損切ライン（%）。", examples=["5.00"])
    take_profit_pct_short: Optional[Decimal] = Field(default=None, description="信用売りの利確ライン（%）。", examples=["10.00"])
    max_positions: Optional[int] = Field(default=None, description="同時保有ポジション数の上限。0 は無制限。", examples=[5])
    max_capital_per_symbol_pct: Optional[Decimal] = Field(default=None, description="1銘柄あたり資金配分上限（対資産総額%）。0 は無制限。", examples=["20.00"])
    enabled: Optional[bool] = Field(default=None, description="Bot の自動運転を有効にするか。", examples=[True])
    long_enabled: Optional[bool] = Field(default=None, description="信用買い（ロング）を許可するか。", examples=[True])
    short_enabled: Optional[bool] = Field(default=None, description="信用売り（ショート）を許可するか。", examples=[True])
    auto_start_enabled: Optional[bool] = Field(default=None, description="取引ループの自動開始/終了を有効にするか。", examples=[True])
    auto_start_time: Optional[str] = Field(default=None, description="自動開始時刻（JST, HH:MM形式）。", examples=["23:30"])
    auto_end_time: Optional[str] = Field(default=None, description="自動終了時刻（JST, HH:MM形式）。", examples=["06:00"])
    auto_close_before_end: Optional[bool] = Field(default=None, description="自動終了前に全ポジションを決済するか。", examples=[True])
    auto_close_minutes: Optional[int] = Field(default=None, description="自動終了の何分前にポジション決済するか。", examples=[5])
    base_capital: Optional[Decimal] = Field(default=None, description="基準元本（USD）。運用資金上限。入金時に更新する。", examples=["320"])
    entry_cooldown_after_stop_loss_min: Optional[int] = Field(
        default=None,
        description="損切後の同一銘柄再エントリー抑制（分）。0 で無効。",
        examples=[45],
        ge=0,
    )


class BotSettingsUpdateResponse(BaseModel):
    """Bot 設定の更新レスポンス。"""

    message: str = Field(description="更新結果メッセージ。", examples=["Settings updated."])
    max_daily_loss: Decimal = Field(description="更新後の日次最大損失上限（USD）。")
    stop_loss_pct: Decimal = Field(description="更新後の信用買い損切ライン（%）。")
    take_profit_pct: Decimal = Field(description="更新後の信用買い利確ライン（%）。")
    stop_loss_pct_short: Decimal = Field(default=Decimal("0"), description="更新後の信用売り損切ライン（%）。")
    take_profit_pct_short: Decimal = Field(default=Decimal("0"), description="更新後の信用売り利確ライン（%）。")
    max_positions: int = Field(description="更新後の同時保有ポジション数上限。")
    max_capital_per_symbol_pct: Decimal = Field(description="更新後の1銘柄あたり資金配分上限（%）。")
    enabled: bool = Field(description="更新後のBot自動運転有効状態。")
    long_enabled: bool = Field(default=True, description="更新後の信用買い許可状態。", examples=[True])
    short_enabled: bool = Field(default=True, description="更新後の信用売り許可状態。", examples=[True])
    auto_start_enabled: bool = Field(default=False, description="更新後の自動開始/終了有効状態。", examples=[True])
    auto_start_time: Optional[str] = Field(default=None, description="更新後の自動開始時刻。", examples=["23:30"])
    auto_end_time: Optional[str] = Field(default=None, description="更新後の自動終了時刻。", examples=["06:00"])
    auto_close_before_end: bool = Field(default=True, description="更新後の終了前自動決済設定。", examples=[True])
    auto_close_minutes: int = Field(default=5, description="更新後の決済実行タイミング（終了N分前）。", examples=[5])
    base_capital: Decimal = Field(default=Decimal("1000000"), description="更新後の基準元本（USD）。", examples=["320"])
    entry_cooldown_after_stop_loss_min: int = Field(
        default=45,
        description="更新後の損切後クールダウン（分）。",
        examples=[45],
        ge=0,
    )


class BotModeUpdateRequest(BaseModel):
    """取引モード切り替えリクエスト。"""

    trading_mode: str = Field(
        description="切り替え先の取引モード。paper または live。",
        examples=["live"],
        pattern="^(paper|live)$",
    )
    confirmed: bool = Field(
        default=False,
        description="paper→live 切り替え時は true が必須。安全確認用。",
        examples=[True],
    )


class BotModeUpdateResponse(BaseModel):
    """取引モード切り替えレスポンス。"""

    previous_mode: str = Field(description="切り替え前の取引モード。", examples=["paper"])
    current_mode: str = Field(description="切り替え後の取引モード。", examples=["live"])
    message: str = Field(description="切り替え結果の補足メッセージ。", examples=["Trading mode changed to live."])
    requires_confirmation: bool = Field(
        default=False,
        description="確認待ち状態か。true の場合、confirmed=true で再リクエストが必要。",
    )
