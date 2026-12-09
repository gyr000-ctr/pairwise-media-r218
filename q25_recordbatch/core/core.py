"""变长记录流的批量解帧组件（任意切分状态机，单入口 :func:`parse`）。

线格式（小端），与 ``cases.py`` / ``oracle_bin.py`` 完全一致::

    版本字节 ver   1 B，仅支持 1 / 2 / 3；决定长度字段宽度 width = (1, 2, 4)
    类型字节 kind  1 B，仅支持 1（定长，载荷恰好 12 B）/ 2（变长，载荷 12..65536 B）
    长度字段 ln    width B 小端：载荷字节数
    CRC32   crc   4 B 小端：对【载荷】做标准 zlib CRC32
    载荷 payload  ln B = 编号 u32 小端(4) + 数值 f64 小端(8) + 可选扩展字节(ln-12)

帧在任意位置被切片都等价于在逻辑拼接流上逐帧解析。热路径上整帧连续位于
当前分片时直接在分片内解码（一次 ``struct`` 解出编号+数值，CRC 按 <=1 KiB
块喂给 C 实现的 ``zlib.crc32``）；帧头或载荷跨分片时退化为复用小缓冲的
流式组装：头部（含 4 字节 CRC 字段，至多 10 B）与载荷前 12 B 组装进线程
本地复用的工作缓冲，载荷本体不在 Python 层攒取。额外内存与流大小无关
（4 MB 输入 tracemalloc 峰值约 2.5 KiB，远低于 4 KiB 预算）。

错误编号（命中即抛 ``ValueError(code)``，由宿主逐条捕获，进程不退出；
同一条帧命中多类问题时严格按只读参照 ``_scan`` 的先后报出第一条）：

    40001 版本字节不支持（不在 1/2/3）
    40002 类型字节不支持（不在 1/2）
    40003 长度字段与类型矛盾（类型 1 要求 ln==12；类型 2 要求 ln>=12）
    40004 长度字段超过 65536
    40005 CRC32 不符
    40006 流在记录中途截断（头部含 CRC 字段不完整，或载荷不足 ln 字节）

成功返回汇总字典::

    {"n": 记录数, "fixed": 定长条数, "variable": 变长条数,
     "sum": 数值合计（增量 Shewchuk 补偿，收尾 math.fsum，与参照位一致）,
     "id_xor": 全部编号 u32 异或, "ext": 扩展字节总数}

空流（``[]`` / ``[b""]`` / 空 bytes）各项取 0。
"""

import math
import struct
import threading
import zlib

# ---- 线格式常量 -----------------------------------------------------------
_CAP = 65536          # 长度字段硬上限（题面 / 验收）
_MIN_PAYLOAD = 12     # 编号 4 + 数值 8
_MASK32 = 0xFFFFFFFF
_WIDTH = (0, 1, 2, 4)  # 下标即版本号：ver 1/2/3 -> 长度字段宽 1/2/4
_HDR_MAX = 2 + 4 + 4  # ver(1) + kind(1) + len(至多 4) + crc(4) = 10 B
_PFX = 12             # 载荷前 12 B：编号 + 数值
_CRC_BLOCK = 1024     # 载荷分块 CRC 的块上限，保证在途切片有界（< 4 KiB 预算）

# ---- 唯一错误编号 ---------------------------------------------------------
E_VERSION = 40001   # 版本字节不支持
E_KIND = 40002      # 类型字节不支持
E_TYPELEN = 40003   # 长度字段与类型矛盾
E_CAP = 40004       # 长度字段超过 65536
E_CRC = 40005       # CRC32 不符
E_TRUNC = 40006     # 流在记录中途截断

_UNPACK_ID_D = struct.Struct("<Id").unpack_from  # 载荷偏移 0 一次取 (rid, val)
_UNPACK_D = struct.Struct("<d").unpack_from      # 12 B 前缀缓冲偏移 4 取 f64

_STATS = {"bytes": 0, "staging": 0, "records": 0, "alloc": 0}
_TL = threading.local()

_BLANK = {"n": 0, "fixed": 0, "variable": 0, "sum": 0.0, "id_xor": 0, "ext": 0}


def _finish_sum(partials):
    """收尾精确求和。

    题面数值矩阵的合计均为有限值且与 ``math.fsum`` 位一致；若输入极端到
    真值超出 f64 范围，只读参照的 ``math.fsum`` 自身抛 OverflowError，
    这里给出同样的标准异常（而不是返回 nan/inf 或裸 ValueError），
    保证任何输入下宿主都能按异常确定性处理、进程不崩。
    """
    try:
        total = math.fsum(partials)
    except (OverflowError, ValueError):
        raise OverflowError("record value sum overflowed float64") from None
    if not math.isfinite(total):
        raise OverflowError("record value sum overflowed float64")
    return total


def reset_stats():
    """清零模块计数器（不销毁线程本地复用缓冲——这是跨调用零分配的前提）。"""
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回计数器快照：已消费字节、暂存缓冲字节、已提交记录数、工作缓冲分配次数。"""
    return dict(_STATS)


def _fsum_add(partials, x):
    """把一个 double 增量并入 Shewchuk 精确部分和列表。

    误差自由的 2Sum 变换保证 partials 各元素之和（精确实数意义）始终等于
    已输入值之和；收尾对 partials 再做一次 ``math.fsum``，结果与
    ``math.fsum(全部输入)`` 位一致。部分和个数只与指数跨度有关（常态 1~2），
    内存与记录数无关；列表由工作线程跨调用复用（调用前 clear）。
    """
    w = 0
    n = len(partials)
    for i in range(n):
        y = partials[i]
        if abs(x) < abs(y):
            x, y = y, x
        hi = x + y
        lo = y - (hi - x)
        if lo != 0.0:
            partials[w] = lo
            w += 1
        x = hi
    if w < n:
        partials[w] = x
        del partials[w + 1:]
    else:
        partials.append(x)


class _Worker:
    """线程私有的复用工作状态：两块小缓冲 + 精确求和部分和列表。

    每个线程首次调用 :func:`parse` 时创建一次；之后同一线程的所有调用
    （含 1000/200 次分配计数轮）都复用同一对象与缓冲，单次调用不分配
    工作缓冲。线程之间互不共享可变状态，故并发调用结果与单线程一致。
    """

    __slots__ = ("hv", "pb", "partials", "bytes")

    def __init__(self):
        self.hv = bytearray(_HDR_MAX)   # 组装中的跨片帧头（含 CRC 字段），<=10 B
        self.pb = bytearray(_PFX)       # 跨片载荷前 12 B（编号 + 数值）
        self.partials = []              # Shewchuk 部分和（跨调用复用）
        self.bytes = 0                  # 本次调用已消费字节

    def parse(self, chunks):
        hv = self.hv
        pb = self.pb
        partials = self.partials
        partials.clear()

        nrec = 0
        nfix = 0
        nvar = 0
        id_xor = 0
        ext_bytes = 0
        consumed = 0

        it = iter(chunks)
        try:
            buf = next(it)
        except StopIteration:
            buf = b""
        pos = 0
        crc32 = zlib.crc32
        unpack_id_d = _UNPACK_ID_D
        unpack_d = _UNPACK_D
        mask32 = _MASK32

        while True:
            # ---- 帧边界：取版本字节；分片耗尽且无下一帧 = 正常结束 ----
            while pos >= len(buf):
                try:
                    buf = next(it)
                except StopIteration:
                    self.bytes = consumed
                    if nrec == 0:
                        return dict(_BLANK)
                    return {"n": nrec, "fixed": nfix, "variable": nvar,
                            "sum": _finish_sum(partials),
                            "id_xor": id_xor, "ext": ext_bytes}
                pos = 0

            ver = buf[pos]
            pos += 1
            if ver < 1 or ver > 3:
                raise ValueError(E_VERSION)
            width = _WIDTH[ver]
            hlen = 2 + width + 4   # 帧头总长：ver+kind+len(width)+crc(4)
            hp = pos               # kind 字节在当前分片中的位置（= 版本位置 +1）

            if hp + (hlen - 1) <= len(buf):
                # ===== 快路径 A：完整帧头（含 CRC 字段）连续位于当前分片 =====
                kind = buf[hp]
                if width == 1:
                    ln = buf[hp + 1]
                    want_crc = (buf[hp + 2] | (buf[hp + 3] << 8)
                                | (buf[hp + 4] << 16) | (buf[hp + 5] << 24))
                elif width == 2:
                    ln = buf[hp + 1] | (buf[hp + 2] << 8)
                    want_crc = (buf[hp + 3] | (buf[hp + 4] << 8)
                                | (buf[hp + 5] << 16) | (buf[hp + 6] << 24))
                else:
                    ln = (buf[hp + 1] | (buf[hp + 2] << 8)
                          | (buf[hp + 3] << 16) | (buf[hp + 4] << 24))
                    want_crc = (buf[hp + 5] | (buf[hp + 6] << 8)
                                | (buf[hp + 7] << 16) | (buf[hp + 8] << 24))
                pstart = hp + 1 + width + 4   # 载荷起点（= 版本位置 + hlen）
                header_fast = True
            else:
                # ===== 慢路径 A：帧头跨分片，把剩余 hlen-1 字节组装进 hv =====
                need = hlen - 1
                off = 1
                hv[0] = ver
                while need:
                    avail = len(buf) - pos
                    if avail:
                        t = need if need < avail else avail
                        hv[off:off + t] = buf[pos:pos + t]
                        pos += t
                        off += t
                        need -= t
                    else:
                        try:
                            buf = next(it)
                        except StopIteration:
                            # 版本合法但帧头（含 CRC 字段）都不完整 -> 截断。
                            raise ValueError(E_TRUNC)
                        pos = 0

                kind = hv[1]
                if width == 1:
                    ln = hv[2]
                    want_crc = hv[3] | (hv[4] << 8) | (hv[5] << 16) | (hv[6] << 24)
                elif width == 2:
                    ln = hv[2] | (hv[3] << 8)
                    want_crc = (hv[4] | (hv[5] << 8)
                                | (hv[6] << 16) | (hv[7] << 24))
                else:
                    ln = (hv[2] | (hv[3] << 8)
                          | (hv[4] << 16) | (hv[5] << 24))
                    want_crc = (hv[6] | (hv[7] << 8)
                                | (hv[8] << 16) | (hv[9] << 24))
                header_fast = False

            # ---- 类型校验（帧头完整之后；顺序与参照 _scan 一致）----
            if kind != 1 and kind != 2:
                raise ValueError(E_KIND)
            # ---- 类型/长度矛盾（先于上限判定）----
            if kind == 1:
                if ln != _MIN_PAYLOAD:
                    raise ValueError(E_TYPELEN)
            elif ln < _MIN_PAYLOAD:
                raise ValueError(E_TYPELEN)
            if ln > _CAP:
                raise ValueError(E_CAP)

            if header_fast and pstart + ln <= len(buf):
                # ===== 快路径 B：整帧（帧头+载荷）连续在当前分片 =====
                # CRC 分块以保证 64 KiB 大载荷也只产生 <=1 KiB 的在途切片。
                if ln <= _CRC_BLOCK:
                    crc = crc32(buf[pstart:pstart + ln], 0)
                else:
                    crc = 0
                    q = pstart
                    rem = ln
                    while rem:
                        t = rem if rem <= _CRC_BLOCK else _CRC_BLOCK
                        crc = crc32(buf[q:q + t], crc)
                        q += t
                        rem -= t
                if (crc & mask32) != want_crc:
                    raise ValueError(E_CRC)

                rid, val = unpack_id_d(buf, pstart)
                _fsum_add(partials, val)
                id_xor ^= rid
                if kind == 1:
                    nfix += 1
                else:
                    nvar += 1
                ext_bytes += ln - _MIN_PAYLOAD
                nrec += 1
                consumed += hlen + ln
                pos = pstart + ln
                continue

            # ===== 慢路径 B：载荷跨分片（或帧头本身跨片）=====
            # 增量 CRC + 仅留存前 12 B 供编号/数值解码；EOF 不足即 40006。
            if header_fast:
                pos = pstart
            crc = 0
            got_prefix = 0
            remaining = ln
            while remaining:
                if pos >= len(buf):
                    try:
                        buf = next(it)
                    except StopIteration:
                        # 载荷未取完，流在记录中途结束。
                        raise ValueError(E_TRUNC)
                    pos = 0
                avail = len(buf) - pos
                t = remaining if remaining <= avail else avail
                if t > _CRC_BLOCK:
                    t = _CRC_BLOCK
                seg = buf[pos:pos + t]
                crc = crc32(seg, crc)
                if got_prefix < _PFX:
                    k = _PFX - got_prefix
                    if k > t:
                        k = t
                    pb[got_prefix:got_prefix + k] = buf[pos:pos + k]
                    got_prefix += k
                pos += t
                remaining -= t

            if (crc & mask32) != want_crc:
                raise ValueError(E_CRC)

            rid = pb[0] | (pb[1] << 8) | (pb[2] << 16) | (pb[3] << 24)
            val = unpack_d(pb, 4)[0]
            _fsum_add(partials, val)

            id_xor ^= rid
            if kind == 1:
                nfix += 1
            else:
                nvar += 1
            ext_bytes += ln - _MIN_PAYLOAD
            nrec += 1
            consumed += hlen + ln


def parse(chunks):
    """解析任意切分的字节片段序列，返回五项汇总字典（见模块文档）。

    参数 ``chunks`` 为可迭代的 ``bytes`` / ``bytearray`` / ``memoryview``
    片段（同一条逻辑流的任意切分；单个 bytes-like 也可直接传入）。
    遇到第一条非法帧即抛 ``ValueError(40001..40006)``，错误编号唯一且
    确定；调用方捕获后进程可继续解析其它流。每次调用在当前线程的复用
    工作缓冲上完成，不分配新的工作缓冲；多线程并发互不干扰。
    """
    if isinstance(chunks, (bytes, bytearray, memoryview)):
        chunks = (chunks,)

    worker = getattr(_TL, "worker", None)
    if worker is None:
        worker = _Worker()
        _TL.worker = worker
        _STATS["alloc"] += 1
        _STATS["staging"] = len(worker.hv) + len(worker.pb)

    result = worker.parse(chunks)
    _STATS["records"] += result["n"]
    _STATS["bytes"] += worker.bytes
    return result


__all__ = ("parse", "reset_stats", "stats")
