
"""变长记录流的批量解析（现象：切碎后条数与合计对不上，记录被吞或粘连）。

线格式与错误编号见 cases.py 的模块说明；错误编号：
40001 版本不支持、40002 类型不支持、40003 长度与类型矛盾、40004 长度超过 65536、
40005 CRC32 不符、40006 流在记录中途结束（截断）。
返回 {"n", "fixed", "variable", "sum", "id_xor", "ext"}：记录数、定长条数、变长条数、
数值之和、编号异或、扩展字节总数；空流各项取 0。
"""

_STATS = {"bytes": 0, "staging": 0, "records": 0, "alloc": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：已消费字节、暂存峰值字节、已提交记录数、工作缓冲分配次数。"""
    return dict(_STATS)


def parse(chunks):
    """chunks: 任意切分的字节片段序列。返回汇总字典。"""
    raise NotImplementedError
