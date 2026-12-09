
"""样本流构造（按种子生成；验收侧另有未公开的构造）。

chunks 是若干样本段，每段只能顺序取一次；window 是窗口样本数。
"""
import array
import random

PUBLIC = ("steady", "ramp", "spike", "nearconst", "empty")
_CACHE = {}


def _arr(vals):
    return array.array("d", vals)


def get(case="steady", seed=7):
    """返回 (样本段列表, 窗口大小)。"""
    key = (case, seed)
    got = _CACHE.get(key)
    if got is not None:
        return got
    rnd = random.Random(seed)
    if case == "empty":
        got = ([], 8)
    elif case == "steady":
        got = ([_arr(rnd.uniform(-1.0, 1.0) for _ in range(64)) for _ in range(6)], 64)
    elif case == "ramp":
        seg = []
        base = 0.0
        for _k in range(5):
            seg.append(_arr(base + 0.25 * i + rnd.gauss(0.0, 1e-3) for i in range(80)))
            base += 20.0
        got = (seg, 96)
    elif case == "spike":
        seg = []
        for k in range(4):
            vals = [rnd.uniform(-1.0, 1.0) for _ in range(48)]
            vals[k] = 1e6
            vals[(k + 7) % 48] = -1e6
            seg.append(_arr(vals))
        got = (seg, 32)
    elif case == "nearconst":
        got = ([_arr(1e6 + 1e-9 * rnd.randrange(-50, 50) for _ in range(48))
                for _k in range(4)], 48)
    elif case == "tiny2":
        got = ([_arr(rnd.choice((5e-324, -5e-324, 1e-308, -1e-308, 1e-310))
                     for _ in range(16))
                for _k in range(3)], 16)
    elif case == "scale":
        got = ([_arr(rnd.choice((1e200, -1e200, 5e199, -5e199)) for _ in range(32))
                for _k in range(3)], 32)
    elif case == "k4":
        got = ([_arr(rnd.uniform(-9.0, 9.0) for _ in range(64)) for _k in range(8)], 64)
    elif case == "mid":
        got = ([_arr(rnd.uniform(-9.0, 9.0) for _ in range(256)) for _k in range(20)], 64)
    elif case == "bulk":
        got = ([_arr(rnd.uniform(-9.0, 9.0) for _ in range(4096)) for _k in range(128)], 256)
    elif case == "gate":
        got = ([_arr(rnd.uniform(-9.0, 9.0) for _ in range(500)) for _k in range(6)], 64)
    else:
        raise ValueError(case)
    _CACHE[key] = got
    return got


def window_of(case, seed=7):
    return get(case, seed)[1]
