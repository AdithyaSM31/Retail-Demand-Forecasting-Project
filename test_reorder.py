from reorder import calc_reorder_qty


def test_reorder_needs_order() -> None:
    # 100 + 1.65 * 20 - 90 = 100 + 33 - 90 = 43
    assert calc_reorder_qty(forecast_4w=100, error_std_4w=20, stock_on_hand=90) == 43


def test_reorder_overstocked_floors_at_zero() -> None:
    # 100 + 1.65 * 20 - 500 = -367 -> 0
    assert calc_reorder_qty(forecast_4w=100, error_std_4w=20, stock_on_hand=500) == 0


def test_reorder_rounds_up() -> None:
    # 100.1 + 0 - 0 -> ceil(100.1) = 101
    assert calc_reorder_qty(forecast_4w=100.1, error_std_4w=0, stock_on_hand=0) == 101
