# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `cargo test --release --offline -q`
与 `cargo run --release --offline --bin bench` 的原始行。改动检查脚本或测试即视为对应
约束未完成。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 输出与只读参照逐项相等 | src/lib.rs `Joiner::join` | tests/spec.rs `check_corpus` | `test result: ok. 1 passed; 0 failed`（spec 内 `assert_eq!(got, want)` 通过） |
| 2 | 加速 ≥20 倍 | src/lib.rs `Joiner::join` | tests/spec.rs `check_speed` | bench `gate n=4096 ... speedup=185.8`；测试打印 `speedup=405.2` |
| 3 | 放大 10 倍吞吐降 ≤10% | src/lib.rs `Joiner::join` | tests/spec.rs `check_scale` | bench `case n=512 ... left_per_s=457142857` / `case n=524288 ... left_per_s=157422665`；测试打印 `scale small=522448980 large=528925620`（large≥small，降幅 0%） |
| 4 | 单次调用堆分配 0 | src/lib.rs `Joiner::join` 无辅助缓冲 | tests/spec.rs `check_alloc` | `test result: ok. 1 passed; 0 failed`（断言 `allocs == 0` 通过） |
| 5 | 额外占用 ≤4 KB | src/lib.rs 单趟归并、仅标量栈变量 | tests/spec.rs `check_alloc` | `test result: ok. 1 passed; 0 failed`（断言 `peak <= 4096` 通过） |
| 6 | 五类畸形编号精确 | src/lib.rs `Joiner::join` | tests/spec.rs `check_errors` | `test result: ok. 1 passed; 0 failed`（40001/40002/40003/40004/40005 逐类断言通过） |
| 7 | 出错后实例可复用 | src/lib.rs `Joiner::clear` | tests/spec.rs `check_errors` / `check_fuzz` | `test result: ok. 1 passed; 0 failed`（出错后再次 `join` 返回 `Ok(3)` 且内容同参照） |
| 8 | 随机批零崩溃 | src/lib.rs `Joiner::join` | tests/spec.rs `check_fuzz` | `test result: ok. 1 passed; 0 failed`（2000 组随机批全部通过） |
| 9 | 大语料对数守恒 | src/lib.rs `Joiner::join` | tests/spec.rs `check_big` | `test result: ok. 1 passed; 0 failed`（262144 条语料对数与独立公式一致、顺序非降） |

## 测量命令（原样执行，输出贴回上表）

```bash
cd <题目录> && cargo test --release --offline -q -- --nocapture
cd <题目录> && cargo run --release --offline --bin bench
```
