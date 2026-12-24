"""Original demonstration fixture. Prices are in whole units."""


def net_price(subtotal, voucher):
    if voucher:
        return subtotal - 8
    return subtotal

