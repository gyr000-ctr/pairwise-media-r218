# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `python check.py` 与
`python bench.py` 的原始行（不要改写、不要只贴结论）。改动检查脚本或测试即视为
对应约束未完成。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 任意切分与整块一致 | core/core.py parse | check.py matrix_split | check.py 的 scale/ 与 speedup= 行 |
| 2 | 吞吐 ≥ 基准 20 倍 | core/core.py parse | check.py gate_speedup | check.py speedup= 行 / bench.py gate 行 |
| 3 | 规模放大 10 倍吞吐降 ≤10% | core/core.py parse | check.py matrix_scale | check.py scale= 行与 bench.py scale_drop= 行 |
| 4 | 4 MB 峰值 ≤ 4 KB | core/core.py parse | check.py matrix_scale | check.py scale=4MB 的 peak_bytes |
| 5 | 单次调用工作缓冲分配 0 | core/core.py _tail | check.py gate_alloc_zero | check.py scale= 行的 alloc 与 1000 次调用后 alloc=0 |
| 6 | 与高精度参照 ≤1e-12 | core/core.py parse 的补偿累加 | check.py matrix_numeric | check.py 通过即无 FAIL 行 |
| 7 | 畸形编号精确且不退出 | core/core.py parse | check.py matrix_bad | check.py 通过即无 FAIL 行 |
| 8 | 重复调用不退化 | core/core.py _tail 复用 | check.py gate_stable | bench.py done 行 |
| 9 | 并发与单线程一致 | core/core.py parse 无共享可变状态 | check.py gate_concurrent | check.py 通过即无 FAIL 行 |

## 测量命令（原样执行，输出贴回上表）

```bash
cd <题目录> && python bench.py
cd <题目录> && python check.py
```

## 说明

- 峰值内存与分配次数由 `check.py` 内嵌的度量段落给出（对 4 MB 输入测峰值）。
- 速率倍数为实现与 `oracle_bin.py` 在同一语料上的比值。
- 任何一行“运行输出”都必须来自上面两条命令的真实输出。
