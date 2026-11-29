"""订单汇总示例（含一处真实缺陷：可变默认参数导致结果跨调用累积）。"""

from collections.abc import Iterable


def collect(prices: Iterable[float], out: list[float] = []) -> list[float]:
    """把价格追加进 out 并返回。"""
    for price in prices:
        out.append(price)
    return out
