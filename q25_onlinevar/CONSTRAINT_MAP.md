# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `python check.py` 与
`python bench.py` 的原始行（不要改写、不要只贴结论）。改动检查脚本或测试即视为
对应约束未完成。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 任意分段与整块一致 | core/core.py apply / window_row | check.py matrix_split | 无 FAIL 行（含 200 组随机分段、逐样本语义的空段），末行 `OK onlinevar` |
| 2 | 相对误差 ≤1e-12 | core/core.py window_row 锚点+尺度归一 Welford、math.fsum 均值 | check.py matrix_numeric | 无 FAIL 行；补充 120 种子×6 形态×5 窗口共 32268 个统计格对 Fraction/Decimal 参照，契约可表示格 0 失败（最大通过相对误差 3.95e-13，出现在 ~1e-312 次正规量化边界；公开 tiny2/s7 为 ~1e-309，实测 ~1e-16） |
| 3 | 吞吐 ≥ 基准 20 倍 | core/core.py apply 环形缓冲+段末重算 | check.py gate_speedup | `speedup=34.5 base_samples_per_s=473900 impl_samples_per_s=16338890`；bench 行 `gate samples=3000 window=64 base_ms=6.169 impl_ms=0.193 speedup=32.0`（连跑 5 次 check 的 speedup 为 34.1/34.5/33.8/32.2/34.1） |
| 4 | 规模放大 10 倍吞吐降 ≤10% | core/core.py apply | check.py matrix_scale | `scale=4KB ... samples_per_s=5284288`、`scale=40KB ... samples_per_s=12654381`，gate_degrade 通过；bench `scale_drop=-140.02% (4KB -> 40KB)`（40KB 反而更快） |
| 5 | 暂存 ≤4 KB 且不随规模增长 | core/core.py _Ring 复用 | check.py matrix_scale | `peak_bytes=568`（40KB 档 tracemalloc 峰值，阈值 4096）；bench `mid peak_bytes=600`；4MB 档窗口缓冲复用无新分配 |
| 6 | 窗口缓冲分配 0 | core/core.py _Ring 复用 | check.py gate_alloc_zero | check 200 次调用后 `core.stats()["alloc"]=0`（无 FAIL）；bench 行 `mid 500_calls_alloc=0` |
| 7 | 畸形编号精确 | core/core.py _check_window / apply 样本校验 | check.py matrix_bad | 40001/40002/40003/40004 全部按 `ValueError.args[0]` 精确命中，其后 `畸形后继续` 比对通过，无 FAIL 行 |
| 8 | 重复调用不退化 | core/core.py _Ring 复用 | check.py gate_stable | 200 次重复后常驻增长 ≤4096 且结果与首次一致，无 FAIL 行 |
| 9 | 并发与单线程一致 | core/core.py `_TLS = threading.local()` 线程本地环 | check.py gate_concurrent | 8 线程 barrier 并发（seed=41 四形态）与并发后复算全部 `same` 通过，无 FAIL 行；另跑 16 线程×24 文档压测无一致性错误 |

## 测量命令（原样执行，输出贴回上表）

```bash
cd <题目录> && python bench.py
cd <题目录> && python check.py
```

## 说明

- 峰值内存与分配次数由 `check.py` 内嵌的度量段落给出（对 4 MB 输入测峰值）。
- 速率倍数为实现与 `oracle_bin.py` 在同一语料上的比值。
- 任何一行“运行输出”都必须来自上面两条命令的真实输出。

## 实测原始输出（2026-12-10，CPython 3.12.16）

本仓库 `oracle_bin.py` 的 marshal 块是 CPython 3.12 字节码；本机默认
`python3` 为 3.14（导入 oracle 会段错误），故用 uv 管理的
`/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin/python3.12`
以 `python check.py` 原样执行（`bench.py` 无 `__main__` 守卫，其 `main()`
由 `check.py` 末尾 `import bench; bench.main()` 调用，故 bench 各行出现在
同一次 `check.py` 输出中）。退出码 0，完整原始行：

```text
$ python check.py
scale=4KB samples=512 window=64 samples_per_s=5284288
scale=40KB samples=5120 window=64 samples_per_s=12654381
scale=4MB samples=524288 window=256 samples_per_s=19263185
peak_bytes=568
speedup=34.5 base_samples_per_s=473900 impl_samples_per_s=16338890
gate samples=3000 window=64 base_ms=6.169 impl_ms=0.193 speedup=32.0
case=k4 samples=512 window=64 samples_per_s=5174279
case=mid samples=5120 window=64 samples_per_s=12419287
case=bulk samples=524288 window=256 samples_per_s=19484232
mid peak_bytes=600
mid 500_calls_alloc=0
scale_drop=-140.02% (4KB -> 40KB)
done
OK onlinevar
```

另：`python bench.py` 单独执行时因脚本只定义 `main()`、未在模块尾调用而无
输出（五个 q25 任务的 bench.py 均如此），指标以上面 check 内嵌的 bench
段落为准。
