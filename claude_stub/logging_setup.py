"""日志配置：文件按天轮转，同时输出到控制台。

调用 setup_logging() 即可，在服务启动时调用一次。目录不存在会自动创建。
"""
import logging
from logging.handlers import TimedRotatingFileHandler

from claude_stub.config import LOG_DIR

LOG_FORMAT = "%(asctime)s | %(levelname)-6s | %(name)s | %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
LOG_BACKUP_COUNT = 1095  # 3 年 ≈ 365*3


def setup_logging() -> None:
    """初始化全局日志配置。

    - 文件：{LOG_DIR}/app.log，按天午夜轮转，保留 3 年
    - 控制台：stderr，同样的格式
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)
    file_handler = TimedRotatingFileHandler(
        LOG_DIR / "app.log",
        when="midnight",
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler])
