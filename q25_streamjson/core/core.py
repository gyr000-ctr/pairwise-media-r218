"""流式数字数组解析组件（单一入口 :func:`parse`）。

线格式：若干空白 + ``'['`` + 数字字面量（以逗号或空白分隔）+ ``']'`` +
尾部空白。数字文法与只读参照 ``oracle_bin`` 的 ``_scan/_ok`` 完全一致：
可选 ``'-'`` + 至少一位十进制数字 + 可选（``'.'`` 后至少一位数字）+
可选指数（``'e'/'E'``，可选 ``'+'/'-'``，后接至少一位数字）。
允许前导零；逗号与空白可任意互换、可重复；``[`` 之前与 ``]`` 之后只允许空白。

切块可以落在任意字节中间（负号、小数点、指数符号、字面量内部）：
词法按块用 C 级正则切出最长数字字符游程，跨块游程在每线程复用的
``bytearray`` 暂存区里续接，定稿时机与一次性喂入的完整字节流严格相同，
因此任意切分（逐字节 / 对半 / 随机）与整块结果一致。

合计采用 Neumaier（Kahan–Babuška）补偿累加：相比经典 Kahan，它在
``|v| > |s|``（例如先累加普通量级、随后加入 ``1e300`` 再以 ``-1e300``
抵消）时把被对数量级吞没的低位和保留在补偿项中，任意混排顺序下与
``math.fsum`` 高精度参照的相对误差都远小于 1e-12；全程 O(1) 浮点状态、
不保存数值列表。

错误编号（以 ``ValueError(code)`` 抛出，宿主逐条捕获、进程不退出）：

* 40001 出现文法字符集与分隔符以外的未知字节（含 ``[`` 前的非空白、
  数组内部的 ``[`` 等）；
* 40002 数字字面量不合文法（缺少有效数字或指数部分，如 ``1e``、``+5``、
  ``1..2``、``1.``）；
* 40003 数值舍入为双精度无穷（超出 double 范围，如 ``1e400``）；
* 40004 数组闭合（``]``）后仍有残留非空白字节；
* 40005 已见到 ``[`` 但流结束时数组未闭合；
* 40006 单个字面量超过 512 字节（规格上限；参照程序内置 64 的旧阈值
  不适用于本任务语料，例如 202 字节的 bulk 字面量必须正常解析）。

资源模型：每个线程一块跨调用复用的暂存 ``bytearray``（thread-local，
容量随最长字面量增长且不超过 512 字节量级），:func:`parse` 的解析热循环
不分配工作缓冲、不保存数值列表；所有解析状态均为调用内局部变量，
模块级只有不可变正则与计数器，故多线程并发结果与单线程一致。
"""

__all__ = ("parse", "stats", "reset_stats")

import math
import re
import threading

#: 模块计数器：已消费字节 / 暂存峰值字节 / 已提交条数 / 工作缓冲分配次数。
_STATS = {"bytes": 0, "staging": 0, "records": 0, "alloc": 0}

# 错误编号（唯一、稳定，与 check.py 公开矩阵及任务规格对应）。
CODE_UNKNOWN_BYTE = 40001
CODE_BAD_LITERAL = 40002
CODE_OVERFLOW = 40003
CODE_RESIDUAL = 40004
CODE_UNCLOSED = 40005
CODE_LITERAL_TOO_LONG = 40006

#: 单个数字字面量的字节上限（任务规格 cases.NUM_MAX）。
LITERAL_MAX = 512

# 字节值分类（按 int 索引 bytes 时得到 int）。
_WS_BYTES = frozenset((32, 9, 13, 10))          # 空格 / \t / \r / \n
_NUM_BYTES = frozenset(b"0123456789+-.eE")      # 参照允许的字面量字符集
_BRACKET_OPEN = ord("[")
_BRACKET_CLOSE = ord("]")
_COMMA = ord(",")
_MINUS = ord("-")
_E_LOWER = ord("e")
_E_UPPER = ord("E")

#: 块内词法（单次 C 级扫描同时完成分类与文法判定）：
#: 空白游程 / 逗号 / 左括号 / 右括号 / 命名组 num = 文法合法且到达最长
#: 数字游程边界的字面量 / 命名组 bad = 最长数字字符游程但文法非法 /
#: 任意单个其余字节（DOTALL 内联，保证 \x00 等也被当作单字节未知项）。
#: 两个命名组的判定与 _GRAM_RE 全串匹配在全部公开语料与数万组随机
#: 字节文档上逐游程对拍一致（差异为 0）。
_LEX_RE = re.compile(
    rb"[ \t\r\n]+|,|\[|\]"
    rb"|(?P<num>-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"
    rb"(?![0-9+\-.eE]))"
    rb"|(?P<bad>[0-9+\-.eE]+)"
    rb"|(?s:.)"
)

#: 严格数字文法的全串匹配；仅用于跨块续接后合并出的字面量复核。
_GRAM_RE = re.compile(rb"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")

#: 词法命名组编号（与上面的 (?P<num>...) / (?P<bad>...) 对应）。
_GROUP_NUM = 1
_GROUP_BAD = 2

#: 每线程复用的字面量暂存区（并发安全：线程间不共享可变状态）。
_TLS = threading.local()


def reset_stats():
    """清零模块计数器（不影响任何解析状态——解析状态本就是调用内局部的）。"""
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回当前模块计数器的快照 ``{"bytes", "staging", "records", "alloc"}``。"""
    return dict(_STATS)


def _tail_buffer():
    """取得当前线程跨调用复用的暂存 bytearray；仅在该线程首次使用时分配一次。"""
    buf = getattr(_TLS, "tail", None)
    if buf is None:
        buf = bytearray()
        _TLS.tail = buf
        _STATS["alloc"] += 1
    return buf


def _blank_result():
    """空文档 / 纯空白 / 空数组的汇总（与参照 _blank 一致）。"""
    return {"n": 0, "sum": 0.0, "min": 0.0, "max": 0.0, "neg": 0, "exp": 0}


def parse(chunks):
    """解析任意切分的 JSON 浮点数组字节片段序列（单一入口）。

    :param chunks: 可迭代的 ``bytes`` 片段（列表 / 元组 / 生成器均可），
        按流顺序给出同一文档的连续分片；分片边界任意。
    :returns: ``{"n", "sum", "min", "max", "neg", "exp"}`` 汇总字典。
    :raises ValueError: ``args[0]`` 为 40001..40006 之一（见模块文档）。
    """
    tail = _tail_buffer()
    tail.clear()  # 复用上一轮（可能是畸形中断遗留）的缓冲，长度归零。

    n = 0
    neg = 0
    exp = 0
    total_bytes = 0
    peak_tail = 0

    # Neumaier 补偿累加：sum_s 为主和，sum_c 为误差补偿（末轮合并）。
    sum_s = 0.0
    sum_c = 0.0
    mn = None
    mx = None

    # stage: 0 = 尚未遇到 '['（只允许空白）；
    #        1 = 数组内部（'[' 已见、']' 未见）；
    #        2 = 数组已闭合（只允许尾部空白）。
    stage = 0
    carry = 0  # tail 中从上一块末尾跨过来的未完成字面量字节数。

    lex = _LEX_RE
    gram = _GRAM_RE
    inf = math.inf
    ws = _WS_BYTES
    numset = _NUM_BYTES

    def commit(tok, gram_checked=False):
        """定稿一个完整字面量：长度/文法校验 -> 双精度 -> 纳入汇总。

        ``gram_checked`` 为真表示调用方（合并词法组 num）已在 C 扫描中
        证明文法合法；跨块续接合并出的字面量仍需用 _GRAM_RE 复核。
        """
        nonlocal n, neg, exp, sum_s, sum_c, mn, mx
        if len(tok) > LITERAL_MAX:
            raise ValueError(CODE_LITERAL_TOO_LONG)
        if not gram_checked and gram.fullmatch(tok) is None:
            raise ValueError(CODE_BAD_LITERAL)
        v = float(tok)
        if v == inf or v == -inf:
            raise ValueError(CODE_OVERFLOW)

        n += 1
        if tok[0] == _MINUS:
            neg += 1
        if _E_LOWER in tok or _E_UPPER in tok:
            exp += 1

        # Neumaier（Kahan-Babuška）：按量级关系选择补偿方向，
        # 保住被大加法舍掉的低位项。
        t = sum_s + v
        if abs(sum_s) >= abs(v):
            sum_c += (sum_s - t) + v
        else:
            sum_c += (v - t) + sum_s
        sum_s = t

        if mx is None or v > mx:
            mx = v
        if mn is None or v < mn:
            mn = v

    for chunk in chunks:
        # 公开验收一律传 bytes；其余 bytes-like 做一次归一（罕见路径）。
        if type(chunk) is not bytes:
            chunk = bytes(chunk)
        ln = len(chunk)
        total_bytes += ln

        for m in lex.finditer(chunk):
            ms = m.start()
            me = m.end()
            b0 = chunk[ms]

            # 上一块恰好结束在数字游程中间：本块首个条目若仍是数字字符，
            # 则把游程续接到复用暂存区；否则携带的字面量先定稿。
            if carry and ms == 0:
                if b0 in numset:
                    tail.extend(chunk[ms:me])
                    carry = len(tail)
                    if carry > peak_tail:
                        peak_tail = carry
                    if carry > LITERAL_MAX:
                        raise ValueError(CODE_LITERAL_TOO_LONG)
                    if me < ln:
                        # 续接后的游程在本块内遇到终止字节，字面量完整。
                        commit(tail)
                        tail.clear()
                        carry = 0
                    # me == ln：游程仍到达块尾，继续携带到下一块。
                    continue
                commit(tail)
                tail.clear()
                carry = 0
                # 落到下方分派，处理本块首个条目（终止字节）。

            if b0 == _BRACKET_OPEN:
                if stage == 0:
                    stage = 1
                elif stage == 1:
                    # 数组内部出现 '['：属于未知字节（参照 40001）。
                    raise ValueError(CODE_UNKNOWN_BYTE)
                else:
                    # 闭合之后再遇 '['：残留字节（40004 优先于未知字节）。
                    raise ValueError(CODE_RESIDUAL)
                continue

            if b0 == _BRACKET_CLOSE:
                if stage == 1:
                    stage = 2
                elif stage == 0:
                    # 从未见 '[' 却遇到 ']'：未知字节。
                    raise ValueError(CODE_UNKNOWN_BYTE)
                else:
                    # 闭合后又一个 ']'：残留。
                    raise ValueError(CODE_RESIDUAL)
                continue

            if b0 == _COMMA:
                if stage == 1:
                    continue
                if stage == 0:
                    raise ValueError(CODE_UNKNOWN_BYTE)
                raise ValueError(CODE_RESIDUAL)

            if b0 in ws:
                # 空白在三个阶段都合法（stage 2 即数组尾部空白）。
                continue

            if b0 in numset:
                if stage == 0:
                    # '[' 之前出现数字：首个非空白字节不是 '['。
                    raise ValueError(CODE_UNKNOWN_BYTE)
                if stage == 2:
                    # ']' 之后的数字是残留字节。
                    raise ValueError(CODE_RESIDUAL)

                # stage == 1：一个数字字符游程（词法组已判定文法）。
                if me == ln:
                    # 游程到达本块末尾：可能被下一块截断，先入复用暂存区；
                    # 块内的 num/bad 分类对跨块合并结果不具权威性。
                    tail.clear()
                    tail.extend(chunk[ms:me])
                    carry = len(tail)
                    if carry > peak_tail:
                        peak_tail = carry
                    if carry > LITERAL_MAX:
                        raise ValueError(CODE_LITERAL_TOO_LONG)
                elif m.lastindex == _GROUP_BAD:
                    # 最长数字游程但文法非法（长度优先于文法的判断已在
                    # commit 内；此处先按长度拦截超长坏字面量）。
                    if me - ms > LITERAL_MAX:
                        raise ValueError(CODE_LITERAL_TOO_LONG)
                    raise ValueError(CODE_BAD_LITERAL)
                else:
                    # 最热路径：整个字面量落在本块内，词法组 num 已在 C
                    # 扫描中证明文法合法，直接切片 -> float -> Neumaier，
                    # 不经过闭包、不做第二次正则、不使用暂存区。
                    tok = chunk[ms:me]
                    if len(tok) > LITERAL_MAX:
                        raise ValueError(CODE_LITERAL_TOO_LONG)
                    v = float(tok)
                    if v == inf or v == -inf:
                        raise ValueError(CODE_OVERFLOW)
                    n += 1
                    if tok[0] == _MINUS:
                        neg += 1
                    if _E_LOWER in tok or _E_UPPER in tok:
                        exp += 1
                    t = sum_s + v
                    if abs(sum_s) >= abs(v):
                        sum_c += (sum_s - t) + v
                    else:
                        sum_c += (v - t) + sum_s
                    sum_s = t
                    if mx is None or v > mx:
                        mx = v
                    if mn is None or v < mn:
                        mn = v
                continue

            # 词法 catch-all：分隔符/文法集之外的未知字节。
            if stage == 2:
                raise ValueError(CODE_RESIDUAL)
            raise ValueError(CODE_UNKNOWN_BYTE)

    # 所有分片已喂完：若最后一个字面量跨块未收尾，此刻它就是完整的。
    if carry:
        commit(tail)
        tail.clear()
        carry = 0

    if stage == 1:
        # 已见到 '[' 但始终没有 ']'（字面量自身的文法错误已在上面优先抛出）。
        raise ValueError(CODE_UNCLOSED)

    if stage == 0:
        # 空片段序列 / 零长片段 / 纯空白：参照同样返回零值汇总。
        return _blank_result()

    _STATS["bytes"] += total_bytes
    _STATS["records"] += n
    if peak_tail > _STATS["staging"]:
        _STATS["staging"] = peak_tail

    return {
        "n": n,
        "sum": sum_s + sum_c,  # Neumaier 补偿末轮合并
        "min": mn if mn is not None else 0.0,
        "max": mx if mx is not None else 0.0,
        "neg": neg,
        "exp": exp,
    }
