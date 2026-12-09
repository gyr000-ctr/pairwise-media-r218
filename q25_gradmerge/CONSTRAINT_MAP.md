# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `python check.py` 与
`python bench.py` 的原始行（不要改写、不要只贴结论）。改动检查脚本或测试即视为
对应约束未完成。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 任意分片组合与精确参照一致 | core/core.py merge | check.py matrix_shape / matrix_numeric | check.py 通过即无 FAIL 行 |
| 2 | 相对误差 ≤1e-12 | core/core.py merge 的补偿累加 | check.py matrix_numeric | check.py 通过即无 FAIL 行 |
| 3 | 吞吐 ≥ 基准 20 倍 | core/core.py merge | check.py gate_speedup | check.py speedup= 行 / bench.py gate 行 |
| 4 | 规模放大 10 倍吞吐降 ≤10% | core/core.py merge | check.py matrix_scale | check.py scale= 行与 bench.py scale_drop= 行 |
| 5 | 暂存 ≤4 KB 且不随规模增长 | core/core.py _buf 复用 | check.py matrix_scale | check.py peak_bytes= 行与 4 MB 档零新分配 |
| 6 | 工作缓冲分配 0 | core/core.py _buf 复用 | check.py gate_alloc_zero | bench.py 1000_calls_alloc= 行 |
| 7 | 畸形编号精确 | core/core.py merge | check.py matrix_bad | check.py 通过即无 FAIL 行 |
| 8 | 重复调用不退化 | core/core.py _buf 复用 | check.py gate_stable | check.py 通过即无 FAIL 行 |
| 9 | 并发与单线程一致 | core/core.py 线程本地缓冲 | check.py gate_concurrent | check.py 通过即无 FAIL 行 |

## 测量命令（原样执行，输出贴回上表）

```bash
cd <题目录> && python bench.py
cd <题目录> && python check.py
```

## 说明

- 峰值内存与分配次数由 `check.py` 内嵌的度量段落给出（对 4 MB 输入测峰值）。
- 速率倍数为实现与 `oracle_bin.py` 在同一语料上的比值。
- 任何一行“运行输出”都必须来自上面两条命令的真实输出。
