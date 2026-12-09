
"""数字数组流构造（按种子生成；验收侧另有未公开的畸形与变体构造）。

线格式：若干空白 + '[' + 数字（以 ',' 或空白分隔）+ ']' + 尾部空白。
数字文法：可选负号 + 十进制数字 + 可选小数部分 + 可选指数部分；
单个字面量不超过 512 字节。数值按双精度正确舍入后进入合计。
"""
import random

WS = b" \t\r\n"
NUM_MAX = 512
PUBLIC = ("small", "wide", "expo", "tiny", "scale", "cancel", "sub", "empty")

_CACHE = {}


def _assemble(lits, seed):
    rnd = random.Random(seed)
    out = [b"["]
    for i, lit in enumerate(lits):
        if i:
            out.append(rnd.choice((b",", b", ", b" ,", b"\n", b" ,\t", b",\r\n ")))
        out.append(lit)
    out.append(b"]")
    out.append(rnd.choice((b"", b"\n", b"  \t")))
    data = b"".join(out)
    entries = []
    for lit in lits:
        e = 1 if (b"e" in lit or b"E" in lit) else 0
        ng = 1 if lit[:1] == b"-" else 0
        entries.append((float(lit), e, ng))
    return data, entries


def _uniform(rnd, count, lo, hi, digits):
    lits = []
    for _ in range(count):
        lits.append(("%.*f" % (digits, rnd.uniform(lo, hi))).encode())
    return lits


def get(case="small", seed=7):
    """返回 (字节串, [(数值, 是否带指数, 是否负), ...])。"""
    key = (case, seed)
    got = _CACHE.get(key)
    if got is not None:
        return got
    rnd = random.Random(seed)
    if case == "empty":
        got = (b"", [])
    elif case == "blank":
        got = (b"  \n\t ", [])
    elif case == "small":
        got = _assemble(_uniform(rnd, 40, -9.0, 9.0, 3), seed)
    elif case == "wide":
        got = _assemble(_uniform(rnd, 300, -1e6, 1e6, 5), seed)
    elif case == "expo":
        got = _assemble([("%de%d" % (i - 60, (i % 9) - 4)).encode() for i in range(120)], seed)
    elif case == "tiny":
        got = _assemble([b"1.5", b"-2.25", b"3e-2", b"-4.5e+3"], seed)
    elif case == "scale":
        got = _assemble([b"1e300", b"-1e300", b"5e299", b"-5e299", b"1e-300", b"3e-301"], seed)
    elif case == "cancel":
        got = _assemble([b"1e16", b"1", b"-1e16", b"3", b"1e-16", b"-1e16", b"1e16"], seed)
    elif case == "sub":
        got = _assemble([b"5e-324", b"-5e-324", b"1e-320", b"-1.5e-320"], seed)
    elif case == "mixed":
        got = _assemble([b"1e300", b"-1e300", b"2", b"-2", b"1e-300", b"-1e-300", b"7"], seed)
    elif case == "k4":
        got = _assemble(_uniform(rnd, 900, -9.0, 9.0, 2), seed)
    elif case == "mid":
        got = _assemble(_uniform(rnd, 9000, -9.0, 9.0, 2), seed)
    elif case == "gate":
        got = _assemble([("%d.%09d" % (i % 97, (i * 7919) % 1000000000)).encode()
                         for i in range(4096)], seed)
    elif case == "med":
        got = _assemble(_uniform(rnd, 56000, -9.0, 9.0, 3), seed)
    elif case == "bulk":
        got = _assemble([("0." + "0" * 196 + "%04d" % (i % 10000)).encode()
                         for i in range(21000)], seed)
    else:
        raise ValueError(case)
    _CACHE[key] = got
    return got


def split(data, mode="whole", seed=7, k=2):
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "bisect":
        m = n // 2
        return [data[:m], data[m:]]
    if mode == "fixed":
        step = max(1, n // k)
        return [data[i:i + step] for i in range(0, n, step)]
    if mode == "random":
        rnd = random.Random(seed)
        if n < 3:
            return [data]
        cuts = sorted(rnd.sample(range(1, n), min(k, n - 1)))
        parts = []
        prev = 0
        for c in cuts:
            parts.append(data[prev:c])
            prev = c
        parts.append(data[prev:])
        return parts
    raise ValueError(mode)
