"""Bot 制御 API 用のリクエスト／レスポンススキーマ。"""

from decimal import Decimal

from pydantic import BaseModel, Field


class BotStatusResponse(BaseModel):
    """Bot の現在状態を表すレスポンス。"""

    trading_mode: str = Field(description="現在の取引モード。paper または live。", examples=["paper"])
    emergency_stop_active: bool = Field(description="緊急停止が有効か。", examples=[False])
    emergency_stop_reason: str | None = Field(description="緊急停止の理由。", examples=[None])
    daily_realized_pl: Decimal = Field(description="本日の実現損益。", examples=["[MASKED_PHONE]"])
    max_daily_loss: Decimal = Field(description="日次最大損失上限。", examples=["[MASKED_PHONE]"])
    stop_loss_pct: Decimal = Field(default=Decimal("0"), description="損切ライン（%）。", examples=["5.00"])
    take_profit_pct: Decimal = Field(default=Decimal("0"), description="利確ライン（%）。", examples=["10.00"])
    max_positions: int = Field(default=0, description="同時保有ポジション数の上限。0 は無制限。", examples=[5])
    max_capital_per_symbol_pct: Decimal = Field(default=Decimal("0"), description="1銘柄あたり資金配分上限（対総資産%）。0 は無制限。", examples=["20.00"])
    bot_enabled: bool = Field(description="Bot の自動運転が有効か。", examples=[False])
    loop_running: bool = Field(default=False, description="取引ループがバックグラウンドで実行中か。", examples=[False])


class BotSettingsUpdateRequest(BaseModel):
    """Bot 設定の更新リクエスト。全フィールド省略可（指定された項目のみ更新）。"""

    max_daily_loss: Decimal | None = Field(default=None, description="日次最大損失上限。", examples=["[MASKED_PHONE]"])
    stop_loss_pct: Decimal | None = Field(default=None, description="損切ライン（%）。", examples=["5.00"])
    take_profit_pct: Decimal | None = Field(default=None, description="利確ライン（%）。", examples=["10.00"])
    max_positions: int | None = Field(default=None, description="同時保有ポジション数の上限。0 は無制限。", examples=[5])
    max_capital_per_symbol_pct: Decimal | None = Field(default=None, description="1銘柄あたり資金配分上限（対総資産%）。0 は無制限。", examples=["20.00"])
    enabled: bool | None = Field(default=None, description="Bot の自動運転を有効にするか。", examples=[True])


class BotSettingsUpdateResponse(BaseModel):
    """Bot 設定の更新レスポンス。"""

    message: str = Field(description="更新結果メッセージ。", examples=["Settings updated."])
    max_daily_loss: Decimal = Field(description="更新後の日次最大損失上限。")
    stop_loss_pct: Decimal = Field(description="更新後の損切ライン（%）。")
    take_profit_pct: Decimal = Field(description="更新後の利確ライン（%）。")
    max_positions: int = Field(description="更新後の同時保有ポジション数上限。")
    max_capital_per_symbol_pct: Decimal = Field(description="更新後の1銘柄あたり資金配分上限（%）。")
    enabled: bool = Field(description="更新後のBot自動運転有効状態。")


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
