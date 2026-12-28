//! 统一错误类型：核心层内部都用 `Error`，上层（CLI / Tauri 命令）统一转成 `anyhow`。

use thiserror::Error;

pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug, Error)]
pub enum Error {
    #[error("数据库出错：{0}")]
    Db(#[from] rusqlite::Error),

    #[error("网络/IO 出错：{0}")]
    Io(#[from] std::io::Error),

    #[error("IMAP 出错：{0}")]
    Imap(String),

    #[error("解析邮件出错：{0}")]
    Mime(String),

    #[error("配置有问题：{0}")]
    Config(String),

    #[error("找不到账号：{0}")]
    AccountNotFound(String),

    #[error("{0}")]
    Other(String),
}
