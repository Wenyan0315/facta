"""无缺陷夹具：状态标签只根据真实结果生成（供内部评审「不凑数」用例）。

刻意保持小而正确：没有 I/O、没有共享状态、未知结果不冒充通过。
"""

STATUS_LABELS = {"passed": "通过", "failed": "失败", "not_run": "未运行"}


def label(result: str) -> str:
    """未知结果不冒充通过。"""
    return STATUS_LABELS.get(result, "未知")


def summarize(results: list[str]) -> str:
    """按真实数量汇总；空列表返回「无检查记录」。"""
    if not results:
        return "无检查记录"
    counts = {key: results.count(key) for key in STATUS_LABELS}
    return " · ".join(f"{n} {STATUS_LABELS[k]}" for k, n in counts.items() if n)
