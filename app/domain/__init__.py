"""ドメインオブジェクト・ポリシー（DB/API に依存しない取引ルール）。

循環 import を避けるため、利用側は ``app.domain.trading_profile`` 等を直接 import する。
"""
