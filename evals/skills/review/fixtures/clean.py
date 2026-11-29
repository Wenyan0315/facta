"""分页计算（对照夹具：无缺陷）。"""


def page_count(total: int, page_size: int) -> int:
    """返回总页数；参数非法时抛 ValueError。"""
    if page_size < 1:
        raise ValueError("page_size 须 ≥ 1")
    if total < 0:
        raise ValueError("total 须 ≥ 0")
    return (total + page_size - 1) // page_size
