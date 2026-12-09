
"""分片构造（按种子生成；验收侧另有未公开的构造）。

一个分片 = {"acc": 逐分量部分和（该分片每个样本梯度之和）, "n": 样本数}。
合并结果 = 逐分量 Σacc / Σn。
"""
import array
import random

PUBLIC = ("equal", "skew", "single", "wide", "empty")
_CACHE = {}


def _arr(vals):
    return array.array("d", vals)


def _mk(count, width, rnd, lo, hi, nlo, nhi):
    out = []
    for _k in range(count):
        n = float(rnd.randrange(nlo, nhi))
        out.append({"acc": _arr(rnd.uniform(lo, hi) * n for _i in range(width)), "n": n})
    return out


def get(case="equal", seed=7):
    """返回 (分片列表, 分量个数)。"""
    key = (case, seed)
    got = _CACHE.get(key)
    if got is not None:
        return got
    rnd = random.Random(seed)
    if case == "empty":
        got = ([], 0)
    elif case == "equal":
        got = (_mk(8, 32, rnd, -1.0, 1.0, 8, 64), 32)
    elif case == "wide":
        got = (_mk(64, 128, rnd, -2.0, 2.0, 4, 512), 128)
    elif case == "single":
        got = (_mk(1, 48, rnd, -3.0, 3.0, 16, 32), 48)
    elif case == "skew":
        sh = []
        for k in range(6):
            n = (1e-6, 1.0, 1e6, 3.0, 1e9, 0.5)[k]
            sh.append({"acc": _arr(rnd.uniform(-1.0, 1.0) * n for _i in range(32)), "n": n})
        got = (sh, 32)
    elif case == "scale":
        sh = []
        for k in range(4):
            sign = 1.0 if k % 2 == 0 else -1.0
            sh.append({"acc": _arr([sign * 1e300, -sign * 1e300, sign * 5e299]),
                       "n": float(k + 1)})
        got = (sh, 3)
    elif case == "cancel":
        sh = [{"acc": _arr([1e16, 1.0, -1e16]), "n": 3.0},
              {"acc": _arr([1.0, -1e16, 1e16]), "n": 5.0}]
        got = (sh, 3)
    elif case == "sub":
        sh = [{"acc": _arr([5e-324, -5e-324, 1e-320]), "n": 4.0},
              {"acc": _arr([-5e-324, 5e-324, -1e-320]), "n": 7.0}]
        got = (sh, 3)
    elif case == "k4":
        got = (_mk(16, 32, rnd, -9.0, 9.0, 8, 4096), 32)
    elif case == "mid":
        got = (_mk(160, 32, rnd, -9.0, 9.0, 8, 4096), 32)
    elif case == "gate":
        got = (_mk(640, 10, rnd, -9.0, 9.0, 8, 4096), 10)
    elif case == "bulk":
        got = (_mk(16384, 32, rnd, -9.0, 9.0, 8, 4096), 32)
    else:
        raise ValueError(case)
    _CACHE[key] = got
    return got
