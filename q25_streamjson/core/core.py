
"""数字数组流的流式解析（现象：切碎后条数与合计对不上）。

线格式与错误编号见 cases.py 的模块说明：
40001 出现不认识的字节、40002 数字字面量不合文法（含超过 64 字节）、
40003 数值超出双精度范围、40004 数组结束后还有内容、40005 数组未闭合。
返回 {"n", "sum", "min", "max", "neg", "exp"}：条数、合计、最小、最大、
负数字面量个数、带指数字面量个数；空输入各项取 0（min/max 取 0.0）。
"""

_STATS = {"bytes": 0, "staging": 0, "records": 0, "alloc": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：已消费字节、暂存峰值字节、已提交条数、工作缓冲分配次数。"""
    return dict(_STATS)


def parse(chunks):
    """chunks: 任意切分的字节片段序列。返回汇总字典。"""
    raise NotImplementedError
