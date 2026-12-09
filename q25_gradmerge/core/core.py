
"""多分片梯度合并（现象：权重跨度一大，合并结果与逐样本累加对不上）。

分片是 {"acc": 逐分量部分和, "n": 样本数}；合并结果逐分量等于 Σacc / Σn。
错误编号：40001 样本数非正或为 NaN、40002 分量个数不一致、
40003 分量含 NaN 或无穷、40004 分片数超过 65536。
空分片列表返回空序列。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、工作缓冲被分配的累计次数。"""
    return dict(_STATS)


def merge(shards):
    """返回逐分量合并结果（可与浮点序列逐项互比）。"""
    raise NotImplementedError
