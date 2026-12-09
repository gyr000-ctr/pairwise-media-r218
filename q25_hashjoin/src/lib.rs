//! 批量连接高频调用段（现象：逐次比较的实现在规模上去后完全跟不上）。
//!
//! 契约：左表键严格升序且两两不同，右表键非降序；输出按“左表顺序、再按右表顺序”写入 out，
//! 返回写入的对数。任何一类错误之后，同一实例仍要能继续处理下一批。
//!
//! 错误编号：40001 左表键未严格升序、40002 右表键非降序、40003 载荷含 NaN 或无穷、
//! 40004 输出缓冲剩余容量不足、40005 条数超过声明容量。
//!
//! 实现要点：
//! - 两侧按键有序，归并连接为 O(left.len() + right.len())，两个指针都只前进，
//!   天然按「左表顺序、再按右表顺序」产出，与只读参照逐项同序。
//! - 键序/载荷校验融合在归并的同一趟扫描里：每行恰在校验通过后才被指针越过，
//!   输入从头到尾只读一遍，大批场景下不产生额外的缓存来回搬运。
//! - 实例不持有任何每批缓冲：声明容量只用于超长校验，工作数据全部留在 `join`
//!   的栈帧里，因此单次调用零堆分配、额外占用只有几个标量，且任何一批报错
//!   都会先回滚本批写入再返回，不污染实例，下一批可直接继续。

pub mod baseline;

pub use baseline::naive_join;

pub const ERR_LEFT_ORDER: u32 = 40001;
pub const ERR_RIGHT_ORDER: u32 = 40002;
pub const ERR_BAD_PAYLOAD: u32 = 40003;
pub const ERR_OUT_FULL: u32 = 40004;
pub const ERR_TOO_MANY: u32 = 40005;

/// 可复用的批连接实例，同一实例连续处理多批。
///
/// 容量声明仅用于 40005 超长校验；实例本身不随批次累积状态，
/// 所以 `clear` 是空操作，出错之后实例依然处于干净可用的状态。
pub struct Joiner {
    left_max: usize,
    right_max: usize,
}

impl Joiner {
    /// 声明左表与右表的最大条数；实例创建后可以复用。
    #[inline]
    pub fn with_capacity(left_max: usize, right_max: usize) -> Self {
        Joiner { left_max, right_max }
    }

    /// 清空上一批留下的状态。本实现没有跨批缓冲，为空操作。
    #[inline]
    pub fn clear(&mut self) {
        // 无持久批状态，无需清理；保留接口以匹配可复用实例契约。
    }

    /// 连接一批：左表严格升序、右表非降序，载荷必须有限。
    ///
    /// 校验顺序：声明容量（40005，最先）→ 归并单趟中的左键严格升序与载荷、
    /// 右键非降序与载荷（40001/40002/40003）→ 写入时逐对守卫输出容量（40004）。
    /// 任一错误都先回滚本批已写入的内容再返回，实例状态不变。
    pub fn join(
        &mut self,
        left: &[(u32, f64)],
        right: &[(u32, f64)],
        out: &mut Vec<(u32, f64, f64)>,
    ) -> Result<usize, u32> {
        // 40005：条数超过声明容量。优先级最高——超长批本身可能同时乱序，
        // 畸形矩阵要求它只返回超容量编号。
        if left.len() > self.left_max || right.len() > self.right_max {
            return Err(ERR_TOO_MANY);
        }

        let start = out.len();
        let cap = out.capacity();
        let ln = left.len();
        let rn = right.len();
        let mut li = 0usize;
        let mut ri = 0usize;
        // 已校验通过的上一个键；None 表示该侧尚未校验任何行。
        let mut lprev: Option<u32> = None;
        let mut rprev: Option<u32> = None;
        let mut err: Option<u32> = None;

        // 单趟归并：每轮恰好让一侧指针越过一个已校验的行。
        'merge: while li < ln || ri < rn {
            if ri == rn || (li < ln && left[li].0 <= right[ri].0) {
                // 取左表下一行并校验（严格升序、载荷有限）。
                let (lkey, lval) = left[li];
                if let Some(prev) = lprev {
                    if lkey <= prev {
                        err = Some(ERR_LEFT_ORDER);
                        break 'merge;
                    }
                }
                if !lval.is_finite() {
                    err = Some(ERR_BAD_PAYLOAD);
                    break 'merge;
                }
                lprev = Some(lkey);
                li += 1;

                // 命中则吞掉右表中同键的整段：逐行校验、逐对按序写入。
                while ri < rn && right[ri].0 == lkey {
                    let (rkey, rval) = right[ri];
                    if let Some(prev) = rprev {
                        if rkey < prev {
                            err = Some(ERR_RIGHT_ORDER);
                            break 'merge;
                        }
                    }
                    if !rval.is_finite() {
                        err = Some(ERR_BAD_PAYLOAD);
                        break 'merge;
                    }
                    rprev = Some(rkey);
                    if out.len() == cap {
                        err = Some(ERR_OUT_FULL);
                        break 'merge;
                    }
                    out.push((lkey, lval, rval));
                    ri += 1;
                }
            } else {
                // 右表当前键在左表无匹配：仍须校验后才能越过。
                let (rkey, rval) = right[ri];
                if let Some(prev) = rprev {
                    if rkey < prev {
                        err = Some(ERR_RIGHT_ORDER);
                        break 'merge;
                    }
                }
                if !rval.is_finite() {
                    err = Some(ERR_BAD_PAYLOAD);
                    break 'merge;
                }
                rprev = Some(rkey);
                ri += 1;
            }
        }

        if let Some(code) = err {
            // 回滚本批写入，调用方缓冲在调用前已有的内容保持不变。
            out.truncate(start);
            return Err(code);
        }

        Ok(out.len() - start)
    }
}
