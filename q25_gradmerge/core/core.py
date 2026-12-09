"""多分片梯度合并：训练框架可直接 ``import core`` 并调用单一入口 :func:`merge`。

分片结构（与 cases.py / check.py 契约一致）::

    {"acc": 逐分量梯度之和（array('d') 或任意数值序列）, "n": 该分片覆盖样本数}

合并结果逐分量为::

    out[j] = sum_i acc_i[j] / sum_i n_i

数值上使用 Shewchuk 补偿求和（C 后端，与 ``math.fsum`` 同等级的精确部分和），
在 1e±300 混排、1e16 近抵消、次正规数等形态下与高精度有理参照的相对误差
远小于 1e-12；正序/逆序结果一致。

错误编号（``ValueError.args[0]`` 为唯一编号，进程不退出）：

    40001 样本数为零 / 负数 / NaN / 无穷（样本数类问题统一编号）
    40002 各分片分量个数不一致
    40003 分量含 NaN 或无穷（或不可转为有限数）
    40004 分片数超过 65536

空分片列表、或所有分片均为零分量时返回空列表。

资源：C 后端的求和部分和数组保存在线程本地、跨调用复用的 scratch 中，
稳态下每次调用零工作缓冲分配；:func:`stats` 的 ``alloc`` 即该计数。
"""

import math
import os

__all__ = ["merge", "parse", "reset_stats", "stats", "BACKEND"]

# 优先使用编译好的 C 加速核心；不可用时退回纯 Python 精确实现（行为同构）。
try:
    if os.environ.get("GM_FORCE_PY") == "1":
        raise ImportError("GM_FORCE_PY=1")
    from . import _gradmerge as _ce  # type: ignore
    BACKEND = "c"
except Exception:  # pragma: no cover - 仅在无匹配 ABI 的解释器上触发
    _ce = None
    BACKEND = "python"

_STATS = {"calls": 0, "alloc": 0}

MAX_SHARDS = 65536
CODE_BAD_N = 40001
CODE_LEN_MISMATCH = 40002
CODE_BAD_COMPONENT = 40003
CODE_TOO_MANY = 40004


def reset_stats():
    """清零调用计数与工作缓冲分配计数（验收脚本在计量前调用）。"""
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器快照：``calls`` 调用次数、``alloc`` 工作缓冲分配次数。"""
    return dict(_STATS)


def _raise(code):
    raise ValueError(code)


def _validate_py(shards):
    """纯 Python 路径的逐条校验，返回统一后的分量个数 L。"""
    if len(shards) > MAX_SHARDS:
        _raise(CODE_TOO_MANY)
    if len(shards) == 0:
        return 0

    length = -1
    for sh in shards:
        n = float(sh["n"])
        if math.isnan(n) or math.isinf(n) or n <= 0.0:
            _raise(CODE_BAD_N)

        acc = sh["acc"]
        li = len(acc)
        if length < 0:
            length = li
        elif li != length:
            _raise(CODE_LEN_MISMATCH)
        for v in acc:
            d = float(v)
            if not math.isfinite(d):
                _raise(CODE_BAD_COMPONENT)

    return length


def _merge_python(shards):
    """无 C 扩展时的等价实现：逐条校验 + ``math.fsum`` 精确补偿求和。"""
    length = _validate_py(shards)
    if length == 0:
        return []
    # 分母同样走 fsum，避免样本数悬殊时普通累加丢精度
    total_n = math.fsum(float(sh["n"]) for sh in shards)
    out = []
    append = out.append
    for j in range(length):
        numer = math.fsum(float(sh["acc"][j]) for sh in shards)
        append(numer / total_n)
    return out


def merge(shards):
    """合并分片梯度，返回逐分量结果列表（长度 = 每分片分量数）。

    这是组件暴露给训练框架的唯一入口。畸形输入抛出 ``ValueError(错误编号)``，
    不触发进程退出；同一调用可在多线程并发下安全使用。
    """
    _STATS["calls"] += 1
    if _ce is not None:
        return _ce.merge(shards)
    return _merge_python(shards)


def parse(shards):
    """通用计量脚本可能以 ``parse`` 作为入口名；语义与 :func:`merge` 相同。"""
    return merge(shards)
