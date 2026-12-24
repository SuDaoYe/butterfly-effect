from delivery import delivery_fee
from pricing import net_price


def test_voucher():
    assert net_price(48, True) == 40


def test_no_voucher():
    assert net_price(30, False) == 30


def test_after_voucher_boundary():
    assert delivery_fee(48, True) == 0


def test_under_boundary():
    assert delivery_fee(30, False) == 4


def test_at_boundary_without_voucher():
    assert delivery_fee(40, False) == 0


def test_pickup():
    assert delivery_fee(20, False, pickup=True) == 0

