//! 批量连接高频调用段（现象：逐次比较的实现在规模上去后完全跟不上）。
//!
//! 契约：左表键严格升序且两两不同，右表键非降序；输出按“左表顺序、再按右表顺序”写入 out，
//! 返回写入的对数。任何一类错误之后，同一实例仍要能继续处理下一批。
//!
//! 错误编号：40001 左表键未严格升序、40002 右表键非降序、40003 载荷含 NaN 或无穷、
//! 40004 输出缓冲剩余容量不足、40005 条数超过声明容量。

pub mod baseline;

pub use baseline::naive_join;

pub const ERR_LEFT_ORDER: u32 = 40001;
pub const ERR_RIGHT_ORDER: u32 = 40002;
pub const ERR_BAD_PAYLOAD: u32 = 40003;
pub const ERR_OUT_FULL: u32 = 40004;
pub const ERR_TOO_MANY: u32 = 40005;

/// 可复用的批连接实例，同一实例连续处理多批。
pub struct Joiner {
    _priv: (),
}

impl Joiner {
    /// 声明左表与右表的最大条数；实例创建后可以复用。
    pub fn with_capacity(left_max: usize, right_max: usize) -> Self {
        let _ = (left_max, right_max);
        todo!()
    }

    /// 清空上一批留下的状态。
    pub fn clear(&mut self) {
        todo!()
    }

    /// 连接一批：左表严格升序、右表非降序，载荷必须有限。
    pub fn join(
        &mut self,
        left: &[(u32, f64)],
        right: &[(u32, f64)],
        out: &mut Vec<(u32, f64, f64)>,
    ) -> Result<usize, u32> {
        let _ = (left, right, out);
        todo!()
    }
}
