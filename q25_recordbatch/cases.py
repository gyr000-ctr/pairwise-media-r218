
"""记录流构造（按种子生成；验收侧另有未公开的畸形构造）。

每帧 = 版本(1) + 类型(1) + 长度(width LE) + payload 的 CRC32(4 LE) + payload。
版本 1/2/3 对应长度字段宽 1/2/4 字节；payload = 编号(u32 LE) + 数值(f64 LE) + 可选扩展字节。
类型 1 定长（payload 恰好 12 字节），类型 2 变长（payload 12..65536 字节）。
"""
import random
import struct
import zlib

WIDTH = {1: 1, 2: 2, 3: 4}
_CACHE = {}
PUBLIC = ("v1", "v2", "v3", "mixed", "empty")


def frame(ver, kind, rid, val, ext=0, ext_byte=0x5A, crc_delta=0):
    payload = struct.pack("<Id", rid & 0xFFFFFFFF, float(val)) + bytes([ext_byte]) * ext
    crc = (zlib.crc32(payload) + crc_delta) & 0xFFFFFFFF
    width = WIDTH[ver]
    head = bytes([ver, kind]) + len(payload).to_bytes(width, "little") + crc.to_bytes(4, "little")
    return head + payload


def _plan(case):
    if case == "v1":
        return [(1, 0)] * 40
    if case == "v2":
        return [(2, 17)] * 30
    if case == "v3":
        return [(2, 40)] * 24
    if case == "mixed":
        return [(1, 0) if i % 2 == 0 else (2, (i % 4) * 9) for i in range(48)]
    if case == "varlong":
        return [(2, 65536 - 12)] * 3
    if case == "k4":
        return [(1, 0) if i % 3 else (2, (i % 5) * 4) for i in range(120)]
    if case == "mid":
        return [(1, 0) if i % 3 else (2, (i % 5) * 4) for i in range(1200)]
    if case == "gate":
        return [(1, 0) if i % 2 else (2, (i % 4) * 6) for i in range(2000)]
    if case == "bulk":
        return [(2, 65536 - 12)] * 64 + [(1, 0)] * 64
    raise ValueError(case)


def get(case="v1", seed=7):
    """返回 (流字节, [(类型, 编号, 数值, 扩展字节数), ...])。"""
    key = (case, seed)
    got = _CACHE.get(key)
    if got is not None:
        return got
    rnd = random.Random(seed)
    if case == "empty":
        got = (b"", [])
    else:
        parts = []
        fields = []
        for k, (kind, ext) in enumerate(_plan(case)):
            rid = (k * 2654435761) & 0xFFFFFFFF
            val = rnd.uniform(-5.0, 5.0)
            ver = 1 + k % 3
            if 12 + ext > (1 << (8 * WIDTH[ver])) - 1:
                ver = 3
            parts.append(frame(ver, kind, rid, val, ext))
            fields.append((kind, rid, val, ext))
        got = (b"".join(parts), fields)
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
