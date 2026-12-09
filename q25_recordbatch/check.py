
"""公开验收：切分 / 版本 / 规模 / 畸形 / 数值五张矩阵 + 两条参照 + 速率/内存/分配。"""
import gc
import math
import sys
import struct
import threading
import time
import tracemalloc
import zlib

import cases
import core
import oracle_bin

COMMON_GUARD = 1

REL = 1e-12
PEAK_MAX = 4096
SPEEDUP = 20.0
DEGRADE = 0.10
ALLOC_ROUNDS = 1000
WS = b" \t\r\n"


def fail(msg):
    print("FAIL " + msg)
    sys.exit(1)


def best_rate(fn, ops, rounds=3):
    best = 0.0
    gc.collect()
    gc.disable()
    try:
        for _ in range(rounds):
            t0 = time.perf_counter()
            fn()
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            rate = ops / dt
            if rate > best:
                best = rate
    finally:
        gc.enable()
    return best


def interleaved(items, rounds=5, warmup=1):
    """items: [(tag, fn, ops, reps)]；每轮里每项重复 reps 次取最小单次用时，
    各轮交替进行，避免“跑得久的尺寸更容易撞上抖动”的偏置；首轮只做预热。"""
    best = {}
    for tag, _fn, _ops, _reps in items:
        best[tag] = 1e9
    gc.collect()
    gc.disable()
    try:
        for r in range(rounds + warmup):
            for tag, fn, ops, reps in items:
                local = 1e9
                for _r in range(reps):
                    t0 = time.perf_counter()
                    fn()
                    dt = time.perf_counter() - t0
                    if dt <= 0.0:
                        dt = 1e-9
                    if dt < local:
                        local = dt
                if r < warmup:
                    continue
                per = local / ops
                if per < best[tag]:
                    best[tag] = per
    finally:
        gc.enable()
    return {tag: 1.0 / per for tag, per in best.items()}


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def gate_speed(mine, base, tag):
    if mine < SPEEDUP * base:
        fail("%s 吞吐 %.0f 不足基准 %.0f 的 %.0f 倍（实测 %.1f 倍）"
             % (tag, mine, base, SPEEDUP, mine / base if base > 0 else 0.0))


def gate_degrade(small, big, tag):
    if small <= 0.0:
        fail("%s 小规模吞吐为 0" % tag)
    if big < (1.0 - DEGRADE) * small:
        fail("%s 规模放大 10 倍后吞吐 %.0f -> %.0f，降幅 %.1f%% 超过 %.0f%%"
             % (tag, small, big, (1.0 - big / small) * 100.0, DEGRADE * 100.0))


def gate_alloc(core, part, tag):
    core.parse(part) if hasattr(core, "parse") else None
    core.reset_stats()
    for _ in range(ALLOC_ROUNDS):
        core.parse(part)
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("%s 在 %d 次调用里新分配工作缓冲 %d 次" % (tag, ALLOC_ROUNDS, left))


def expect_code(fn, code, tag):
    try:
        fn()
    except ValueError as e:
        if not e.args or e.args[0] != code:
            fail("%s 错误编号 %r 期望 %d" % (tag, e.args[:1], code))
        return
    except Exception as e:  # noqa: BLE001
        fail("%s 抛了 %r 期望 ValueError(%d)" % (tag, type(e).__name__, code))
    fail("%s 未报错（期望 %d）" % (tag, code))


def concurrency(fn, docs, compare, threads=8, rounds=2):
    errors = []
    barrier = threading.Barrier(threads)

    def work(k):
        try:
            barrier.wait()
            for r in range(rounds):
                doc, exp = docs[(k + r) % len(docs)]
                compare(fn(doc), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    pool = [threading.Thread(target=work, args=(k,)) for k in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    if errors:
        fail(errors[0])
    for doc, exp in docs:
        compare(fn(doc), exp, "并发后复算")


def gate_stable(fn, tag, rounds=1200):
    """稳定性：重复 rounds 次后工作缓冲不再分配、常驻追踪内存不增长、结果与首次一致。"""
    gc.collect()
    first = fn()
    base, peak = _traced(fn)
    last = None
    for _ in range(rounds):
        last = fn()
    final, _peak = _traced(fn)
    if final - base > 4096:
        fail("%s 重复 %d 次后常驻分配增长 %d 字节，超过 4096" % (tag, rounds, final - base))
    if final - base > max(1, int(0.05 * peak)):
        fail("%s 重复 %d 次后常驻分配增长 %d 字节，超过峰值的 5%%"
             % (tag, rounds, final - base))
    if last != first:
        fail("%s 重复 %d 次后结果与首次不一致" % (tag, rounds))
    return peak


def _traced(fn):
    gc.collect()
    tracemalloc.start()
    tracemalloc.reset_peak()
    fn()
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return cur, peak


HDR = 2


def expected(fields):
    if not fields:
        return {"n": 0, "fixed": 0, "variable": 0, "sum": 0.0, "id_xor": 0, "ext": 0}
    xor = 0
    for _k, rid, _v, _e in fields:
        xor ^= rid & 0xFFFFFFFF
    return {"n": len(fields),
            "fixed": sum(1 for f in fields if f[0] == 1),
            "variable": sum(1 for f in fields if f[0] == 2),
            "sum": math.fsum(f[2] for f in fields),
            "id_xor": xor,
            "ext": sum(f[3] for f in fields)}


def same(got, exp, tag):
    if not isinstance(got, dict):
        fail(tag + " 结果不是字典")
    for k in ("n", "fixed", "variable", "id_xor", "ext"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    g = float(got.get("sum", 0.0))
    e = float(exp["sum"])
    if g != e and abs(g - e) > REL * max(1.0, abs(e)):
        fail("%s sum=%r 期望 %r" % (tag, g, e))


def run(parts, fn=None):
    fn = core.parse if fn is None else fn
    return fn(parts)


def matrix_split():
    for case in ("v1", "v2", "v3", "mixed", "varlong", "k4"):
        data, fields = cases.get(case)
        exp = expected(fields)
        for mode in ("whole", "byte", "bisect"):
            if mode == "byte" and len(data) > 40000:
                continue
            same(run(cases.split(data, mode)), exp, "%s/%s" % (case, mode))
        for s, k in ((1, 2), (2, 5), (3, 23), (4, 97), (5, 401)):
            same(run(cases.split(data, "random", seed=s, k=k)), exp, "%s/rand%d" % (case, s))
    data, fields = cases.get("mixed")
    exp = expected(fields)
    for seed in range(1000):
        same(run(cases.split(data, "random", seed=seed, k=1 + seed % 60)), exp,
             "mixed/rand%d" % seed)
    # 字段边界：版本字节、长度字段高低字节、CRC 字节前后各切一刀
    data, fields = cases.get("k4")
    exp = expected(fields)
    off = 0
    cuts = set()
    while off < len(data) and len(cuts) < 400:
        ver = data[off]
        width = (1, 2, 4)[ver - 1]
        cuts.update((off + 1, off + 2, off + 2 + width, off + 2 + width + 1,
                     off + 2 + width + 4))
        ln = int.from_bytes(data[off + 2:off + 2 + width], "little")
        off += 2 + width + 4 + ln
    for cut in sorted(cuts):
        if 0 < cut < len(data):
            same(run([data[:cut], data[cut:]]), exp, "k4/cut%d" % cut)


def matrix_version():
    streams = []
    for case in ("v1", "v2", "v3", "mixed"):
        data, fields = cases.get(case)
        streams.append((case, data, expected(fields)))
    for _round in range(3):
        for case, data, exp in streams:
            same(run((data,)), exp, "版本连续/" + case)
    for case, data, exp in streams:
        same(run(cases.split(data, "byte")), exp, "版本逐字节/" + case)
    mixed = cases.get("mixed")[0]
    same(run([mixed, mixed]), expected(cases.get("mixed")[1] * 2), "两数组合并")
    same(core.parse([]), expected([]), "空片段序列")
    same(core.parse([b""]), expected([]), "零长片段")


def matrix_scale():
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        data, fields = cases.get(case)
        same(run((data,)), expected(fields), "规模" + label)
    gate = interleaved([(c, (lambda d=cases.get(c)[0]: core.parse((d,))),
                         len(cases.get(c)[1]), 3) for c in ("k4", "mid")], rounds=9)
    shown = interleaved([("bulk", (lambda d=cases.get("bulk")[0]: core.parse((d,))),
                         len(cases.get("bulk")[1]), 1)], rounds=2, warmup=0)
    data, fields = cases.get("bulk")
    core.reset_stats()
    _r, peak = peak_of(lambda: core.parse((data,)))
    st = core.stats()
    if peak > PEAK_MAX:
        fail("4MB 输入下单次调用峰值 %d 字节超过 %d" % (peak, PEAK_MAX))
    if st["records"] != len(fields):
        fail("4MB 输入自报记录数 %d != %d" % (st["records"], len(fields)))
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        d, f = cases.get(case)
        rate = gate.get(case, shown.get(case))
        print("scale=%s bytes=%d recs=%d%s"
              % (label, len(d), len(f), "" if rate is None else " recs_per_s=%.0f" % rate))
    print("peak_bytes=%d" % peak)
    gate_degrade(gate["k4"], gate["mid"], "记录流")


def matrix_bad():
    good = cases.frame(1, 1, 7, 1.5)
    bad = [
        (40001, bytes([0, 1, 12]) + b"\x00" * 4 + b"\x00" * 12),
        (40002, bytes([1, 9, 12]) + b"\x00" * 4 + b"\x00" * 12),
        (40003, bytes([1, 1, 20]) + b"\x00" * 4 + b"\x00" * 20),
        (40003, bytes([1, 2, 8]) + b"\x00" * 4 + b"\x00" * 8),
        (40005, cases.frame(2, 2, 5, 2.0, 4, crc_delta=1)),
        (40006, cases.frame(1, 1, 1, 1.0) + bytes([2, 2, 0, 40]) + b"\x00" * 4 + b"\x00" * 10),
    ]
    for code, data in bad:
        expect_code(lambda d=data: core.parse((good, d)), code, "畸形 %d" % code)
    data, fields = cases.get("k4")
    same(run(cases.split(data, "bisect")), expected(fields), "畸形后继续")
    # 长度超过上限
    over = cases.frame(3, 2, 1, 1.0, 0)
    over = over[:2] + (70000).to_bytes(4, "little") + over[6:]
    expect_code(lambda: core.parse((over,)), 40004, "畸形 40004")


def matrix_numeric():
    for vals in ([1e300, -1e300, 5e299, -5e299, 1e-300],
                 [1e16, 1.0, -1e16, 3.0, 1e-16],
                 [5e-324, -5e-324, 1e-320, -1.5e-320],
                 [1e308, -1e308, 1e308, -1e308, 1.0]):
        parts = []
        fields = []
        for k, v in enumerate(vals):
            parts.append(cases.frame(2, 2, 100 + k, v, 3))
            fields.append((2, 100 + k, v, 3))
        data = b"".join(parts)
        same(run((data,)), expected(fields), "数值%d" % len(vals))
        same(run(cases.split(data, "byte")), expected(fields), "数值%d/逐字节" % len(vals))


def gate_speedup():
    data, fields = cases.get("gate")
    parts = cases.split(data, "fixed", k=8)
    base = best_rate(lambda: oracle_bin.baseline([bytes(p) for p in parts]),
                     len(fields), rounds=1)
    mine = best_rate(lambda: core.parse(parts), len(fields), rounds=5)
    gate_speed(mine, base, "记录流")
    print("speedup=%.1f base_recs_per_s=%.0f impl_recs_per_s=%.0f"
          % (mine / base if base > 0 else 0.0, base, mine))


def gate_alloc_zero():
    data, fields = cases.get("mid")
    core.parse((data,))
    core.reset_stats()
    for _ in range(ALLOC_ROUNDS):
        core.parse((data,))
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("40KB 输入在 %d 次调用里新分配工作缓冲 %d 次" % (ALLOC_ROUNDS, left))


def gate_concurrent():
    docs = []
    for case in ("v1", "mixed", "varlong", "k4"):
        data, fields = cases.get(case, 21)
        docs.append((cases.split(data, "bisect"), expected(fields)))
    concurrency(lambda parts: core.parse(parts), docs, same)


def main():
    matrix_split()
    matrix_version()
    matrix_scale()
    matrix_bad()
    matrix_numeric()
    gate_speedup()
    gate_alloc_zero()
    data, fields = cases.get("k4")
    gate_stable(lambda: core.parse((data,)), "记录流", rounds=200)
    gate_concurrent()
    import bench
    bench.main()
    print("OK recordbatch")
    sys.exit(0)


if __name__ == "__main__":
    main()
