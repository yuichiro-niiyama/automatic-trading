"""注文前バリデーションサービス。"""

from typing import Optional

from dataclasses import dataclass, field

@dataclass
class ValidationResult:
    """注文前バリデーションの結果。"""

    valid: bool
    message: str
    available_cash: float = 0.0
    current_position_qty: float = 0.0
    checks: list[dict[str, object]] = field(default_factory=list)


class OrderValidationService:
    """paper/live 共通の注文前バリデーションを担当するサービス。"""

    def validate(
        self,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        available_cash: float,
        current_position_qty: float,
        existing_pending_qty: float,
        budget_capital: Optional[float] = None,
        max_capital_per_symbol_pct: Optional[float] = None,
    ) -> ValidationResult:
        """注文の妥当性をチェックし、結果を返す。

        信用買い・信用売り（空売り）両方に対応。
        1. 資金余力（買い・売りとも）
        2. ポジション上限（bot_settings の max_capital_per_symbol_pct）
        3. 二重発注（同一銘柄・方向の未決済注文）
        4. 売りは保有数量を超えても空売りとして許可

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY または SELL）。
            qty: 注文数量。
            price: 想定価格。
            available_cash: 利用可能資金。
            current_position_qty: 現在の保有数量（正=買い, 負=売り）。
            existing_pending_qty: 同一銘柄・方向の未決済注文数量。
            budget_capital: 基準元本上限。指定時は available_cash と併用して実効資金を決める。
            max_capital_per_symbol_pct: 1銘柄あたり資金配分上限（%）。0 または未指定でチェック省略。

        Returns:
            チェック結果を含む ValidationResult（valid=True/False, message, checks）。
        """
        checks: list[dict[str, object]] = []
        effective_cash = available_cash
        if budget_capital is not None and budget_capital > 0:
            effective_cash = min(available_cash, budget_capital)

        # 1. 資金余力チェック
        required = qty * price
        if required > effective_cash:
            return ValidationResult(
                valid=False,
                message=f"資金不足: 必要 {required:.2f}, 利用可能 {effective_cash:.2f}",
                available_cash=effective_cash,
                current_position_qty=current_position_qty,
                checks=[{"check": "buying_power", "result": "fail", "required": required, "available": available_cash}],
            )
        checks.append({"check": "buying_power", "result": "pass", "required": required, "available": effective_cash})

        # 2. ポジション上限チェック（bot_settings の配分%を使用。0 は無制限）
        new_total = abs(current_position_qty) + qty
        if max_capital_per_symbol_pct and max_capital_per_symbol_pct > 0:
            max_qty = max(0.0001, effective_cash * (max_capital_per_symbol_pct / 100.0) / price)
            if new_total > max_qty and side == "BUY" and current_position_qty >= 0:
                return ValidationResult(
                    valid=False,
                    message=f"ポジション上限超過: 予定 {new_total} 株, 上限 {max_qty} 株",
                    available_cash=available_cash,
                    current_position_qty=current_position_qty,
                    checks=[{"check": "position_limit", "result": "fail", "planned": new_total, "max": max_qty}],
                )
            if new_total > max_qty and side == "SELL" and current_position_qty <= 0:
                return ValidationResult(
                    valid=False,
                    message=f"ポジション上限超過: 予定 {new_total} 株, 上限 {max_qty} 株",
                    available_cash=available_cash,
                    current_position_qty=current_position_qty,
                    checks=[{"check": "position_limit", "result": "fail", "planned": new_total, "max": max_qty}],
                )
            checks.append({"check": "position_limit", "result": "pass", "planned": new_total, "max": max_qty})
        else:
            checks.append({"check": "position_limit", "result": "skip", "planned": new_total})

        # 3. 二重発注チェック
        if existing_pending_qty > 0:
            return ValidationResult(
                valid=False,
                message=f"同一銘柄・方向の未決済注文あり: {existing_pending_qty} 株",
                available_cash=available_cash,
                current_position_qty=current_position_qty,
                checks=[{"check": "duplicate_order", "result": "fail", "pending_qty": existing_pending_qty}],
            )
        checks.append({"check": "duplicate_order", "result": "pass"})

        # 4. 売り: 保有数量を超える場合は空売りとして許可（リスク管理に委ねる）
        if side == "SELL" and current_position_qty > 0 and qty > current_position_qty:
            checks.append({"check": "position_check", "result": "short_entry", "held": current_position_qty, "sell": qty})
        else:
            checks.append({"check": "position_check", "result": "pass"})

        return ValidationResult(
            valid=True,
            message="ok",
            available_cash=available_cash,
            current_position_qty=current_position_qty,
            checks=checks,
        )
