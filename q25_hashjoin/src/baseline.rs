//! 只读参照实现：逐次比较的直白版本。不要修改；行为与性能倍数都以它为准。
//!
//! 语义与 `Joiner::join` 相同：按左表顺序、再按右表顺序输出所有键相等的组合。

#[inline(never)]
pub fn naive_join(
    left: &[(u32, f64)],
    right: &[(u32, f64)],
    out: &mut Vec<(u32, f64, f64)>,
) -> usize {
    let mut n = 0usize;
    for l in left.iter() {
        for r in right.iter() {
            if r.0 == l.0 {
                out.push((l.0, l.1, r.1));
                n += 1;
            }
        }
    }
    n
}
