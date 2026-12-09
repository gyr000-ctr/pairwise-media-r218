
"""滑动窗口的在线均值与标准差（现象：长序列跑久了与逐窗口精确重算对不上）。

chunks 是样本段序列（每段只能顺序取一次），window 是窗口样本数；
每段取完给出一组 (窗口样本数, 均值, 标准差)，标准差按总体标准差计。
错误编号：40001 窗口非正、40002 窗口超过 65536、40003 样本为 NaN、40004 样本为无穷。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、窗口缓冲被分配的累计次数。"""
    return dict(_STATS)


def apply(chunks, window):
    """返回每段一组 (窗口样本数, 均值, 标准差)。"""
    raise NotImplementedError
