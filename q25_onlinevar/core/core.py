"""滑动窗口的在线均值与总体标准差。

服务按段（chunk）推进：每喂完一段，回吐当前窗口（整条汇聚流最近 ``window``
个样本，不足则取全部）的 ``(样本数, 均值, 标准差)``。

数值策略（对应“长序列跑久了与逐窗口精确重算对不上”）：

* 窗口缓冲是定长 ``array('d')`` 环形数组，跨调用复用、只在窗口变大时重新
  分配，分配次数计入 ``stats()["alloc"]``；
* 每个段末对环内当前窗口做一次“锚点 + 尺度归一”的稳定重算：以最旧样本
  为锚求偏差 ``d = x - a``（近常数场景下减法精确、避开 1e6 量级的抵消），
  再以 ``s = max|d|`` 归一（次正规跨量级混排时平方不会下溢为 0），在
  ``[-1, 1]`` 域用 Welford 累加二阶矩，最后按尺度还原；均值用
  ``math.fsum`` 精确求和后除以 n；
* 校验顺序：窗口非正 -> 40001；窗口超过 65536 -> 40002；样本 NaN ->
  40003；样本为正负无穷 -> 40004。出错后环状态在下次入口调用时整体
  复位，同一入口可继续统计；
* 窗口缓冲按线程本地持有，八线程并发各自复用自己的环，结果互不干扰。

错误编号以 ``ValueError(编号)`` 的形式抛出（``e.args[0]`` 即五位编号）。
"""

import array
import math
import threading

__all__ = ("apply", "parse", "reset_stats", "stats", "OnlineWindow")

MAX_WINDOW = 65536
CODE_WINDOW_NONPOS = 40001
CODE_WINDOW_TOO_LARGE = 40002
CODE_NAN = 40003
CODE_INF = 40004

_INF = float("inf")
_NINF = float("-inf")

_STATS = {"calls": 0, "alloc": 0}
_TLS = threading.local()


def reset_stats():
    """清零调用计数与窗口缓冲分配计数（不清空已复用的缓冲）。"""
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回 ``{"calls": 调用次数, "alloc": 窗口缓冲累计分配次数}`` 的副本。"""
    return dict(_STATS)


def _check_window(window):
    """校验窗口宽度，返回规范化后的 int 宽度；畸形抛固定五位编号。"""
    if window <= 0:
        raise ValueError(CODE_WINDOW_NONPOS)
    if window > MAX_WINDOW:
        raise ValueError(CODE_WINDOW_TOO_LARGE)
    return window if type(window) is int else int(window)


class _Ring:
    """线程本地复用的定长双精度环形缓冲及本次调用的推进位置。"""

    __slots__ = ("buf", "cap", "pos", "total")

    def __init__(self):
        self.buf = array.array("d")
        self.cap = 0
        self.pos = 0       # 下一个写入槽；窗口写满后即最旧样本所在槽
        self.total = 0     # 本次调用累计摄入样本数

    def reset(self, w):
        if self.cap < w:
            # 仅在首次使用或窗口宽度增长时分配；同宽度/更小窗口跨调用复用。
            self.buf = array.array("d", [0.0]) * w
            self.cap = w
            _STATS["alloc"] += 1
        self.pos = 0
        self.total = 0


def _thread_ring():
    ring = getattr(_TLS, "ring", None)
    if ring is None:
        ring = _Ring()
        _TLS.ring = ring
    return ring


def _ring_values(buf, w, start, n):
    """按时间顺序产出环内当前窗口的 n 个原始值（不切片、不分配容器）。"""
    j = 0
    i = start
    while j < n:
        yield buf[i]
        i += 1
        if i >= w:
            i -= w
        j += 1


def _scaled_values(buf, w, start, n, scale):
    """产出归一化值 x / scale，保证求和不随极端量级溢出。"""
    j = 0
    i = start
    while j < n:
        yield buf[i] / scale
        i += 1
        if i >= w:
            i -= w
        j += 1


def _welford_scaled(buf, w, start, n, anchor, scale):
    """在归一化域 q = (x - anchor) / scale 上做 Welford 一阶/二阶矩。

    返回 ``(mq, m2)``：q 的 running mean 与 M2（未除以 n）。调用方保证
    ``scale > 0`` 且所有 q 有限；遍历按环内时间顺序、不切片。
    """
    mq = 0.0
    m2 = 0.0
    k = 0
    j = 0
    i = start
    while j < n:
        q = (buf[i] - anchor) / scale
        k += 1
        delta = q - mq
        mq += delta / k
        m2 += delta * (q - mq)
        i += 1
        if i >= w:
            i -= w
        j += 1
    return mq, m2


def window_row(buf, w, pos, total):
    """对环内当前窗口重算 ``(n, mean, std)``，总体标准差。

    ``pos`` 为环形写指针（写满时等于最旧样本槽），``total`` 为累计样本数。
    纯函数式计算：不修改缓冲，不产生窗口容器分配。

    数值内核为“锚点 + 尺度归一”的稳定重算：以最旧样本为锚求偏差
    ``d = x - a``（近常数场景下减法精确，避开 1e6 量级的均值抵消），
    以 ``s = max|d|`` 归一后在 ``[-1,1]`` 域累加 Welford 二阶矩（次正规
    跨量级混排时平方不会下溢），再按尺度还原均值与标准差。若偏差减法在
     float 极值（如 ±1e308 对减）时溢出，则退化为以 ``M = max|x|`` 归一
    的同构路径，保证全 float 值域内不产生 inf/NaN。
    """
    if total == 0:
        # 当前段（及之前）没有任何样本：参照契约固定回吐零组。
        return (0, 0.0, 0.0)
    n = total if total < w else w
    if total <= w:
        start = 0
    else:
        start = pos

    anchor = buf[start]

    # 第一遍：s = max |x - anchor|，同时求 M = max |x| 供极值回退。
    scale = 0.0
    mag_max = 0.0
    j = 0
    i = start
    while j < n:
        x = buf[i]
        ax = x if x >= 0.0 else -x
        if ax > mag_max:
            mag_max = ax
        d = x - anchor
        if d < 0.0:
            d = -d
        if d > scale:
            scale = d
        i += 1
        if i >= w:
            i -= w
        j += 1

    if scale == 0.0:
        # 所有样本与锚点相等（含窗口宽度 1）：均值即锚点、标准差精确为 0。
        return (n, anchor, 0.0)

    if math.isfinite(scale):
        mq, m2 = _welford_scaled(buf, w, start, n, anchor, scale)
        std = scale * math.sqrt(m2 / n)
    else:
        # 极值跨号导致锚点偏差溢出：改用最大模值归一（此形态下各样本同属
        # 大量级、相对展布 O(1)，无需锚点小偏差精度）。
        _mq, m2 = _welford_scaled(buf, w, start, n, 0.0, mag_max)
        std = mag_max * math.sqrt(m2 / n)

    # 均值用原始双精度值的精确求和（一次正确舍入），在均值接近 0 而样本
    # 量级较大时仍保持 ~1e-16 相对精度；极端同号大量级下原始和可能溢出，
    # 退化为按最大模值归一后求和再还原（均值是样本的凸组合，必不超过 M）。
    try:
        mean = math.fsum(_ring_values(buf, w, start, n)) / n
    except OverflowError:
        mean = float("inf")
    if not math.isfinite(mean):
        mean = mag_max * (math.fsum(_scaled_values(buf, w, start, n, mag_max)) / n)
    return (n, mean, std)


def apply(chunks, window):
    """按段推进统计，返回每段一组 ``(窗口样本数, 均值, 总体标准差)``。

    ``chunks`` 为样本段的可迭代序列，每段顺序取一次；空段也会回吐一组
    ``(0, 0.0, 0.0)``；``chunks`` 本身为空时返回空列表。
    """
    _STATS["calls"] += 1
    w = _check_window(window)
    ring = _thread_ring()
    ring.reset(w)
    buf = ring.buf
    inf = _INF
    ninf = _NINF

    out = []
    append_row = out.append
    pos = 0       # 下一个写入槽；写满后即最旧样本所在槽
    total = 0     # 本次调用累计摄入样本数

    for chunk in chunks:
        for x in chunk:
            # 畸形样本拦截（先 NaN 再无穷，编号固定且互斥）。
            if x != x:
                raise ValueError(CODE_NAN)
            if x == inf or x == ninf:
                raise ValueError(CODE_INF)
            buf[pos] = x
            pos += 1
            if pos == w:
                pos = 0
            total += 1
        append_row(window_row(buf, w, pos, total))

    ring.pos = pos
    ring.total = total
    return out


# 兼容可能存在的 parse 入口（与 apply 同签名）。
parse = apply


class OnlineWindow:
    """有状态的单实例在线窗口统计器：按段推进、可随时切换窗口并各自复位。

    与模块级 :func:`apply` 相同的数值内核，但缓冲归实例所有，适合观测服务
    持有一个长生命周期组件、逐段 ``push`` 的用法::

        stat = OnlineWindow(64)
        row = stat.push(some_chunk)      # 每段回吐 (n, mean, std)
        stat.reset(4096)                 # 切换窗口宽度并复位
        rows = stat.apply(chunks)        # 或一次性推进多段
    """

    __slots__ = ("_ring", "_w")

    def __init__(self, window):
        self._ring = _Ring()
        self._w = _check_window(window)
        self._ring.reset(self._w)

    def reset(self, window=None):
        """复位统计；给定新窗口宽度时切换宽度（缓冲不足才重新分配）。"""
        if window is not None:
            self._w = _check_window(window)
        self._ring.reset(self._w)
        return self

    def push(self, chunk):
        """摄入一个样本段，返回该段结束后的 ``(n, mean, std)``。

        环形写指针与累计数保存在实例缓冲上，因此多次 ``push`` 构成同一条
        连续流；``reset`` 后重新开始。
        """
        w = self._w
        ring = self._ring
        buf = ring.buf
        inf = _INF
        ninf = _NINF
        pos = ring.pos
        total = ring.total
        for x in chunk:
            if x != x:
                raise ValueError(CODE_NAN)
            if x == inf or x == ninf:
                raise ValueError(CODE_INF)
            buf[pos] = x
            pos += 1
            if pos == w:
                pos = 0
            total += 1
        ring.pos = pos
        ring.total = total
        return window_row(buf, w, pos, total)

    def apply(self, chunks):
        """推进若干段，返回每段一组结果（语义同模块级 :func:`apply`）。"""
        return [self.push(chunk) for chunk in chunks]
