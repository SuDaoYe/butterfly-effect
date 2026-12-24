from pricing import net_price


def delivery_fee(subtotal, voucher, pickup=False):
    if pickup or net_price(subtotal, voucher) >= 40:
        return 0
    return 4

