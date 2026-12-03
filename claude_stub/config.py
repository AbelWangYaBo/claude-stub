"""常量：路径、官方域名、端口。"""
from pathlib import Path

# 项目根目录。运行数据都放在它下面，项目整体挪位置不需要改任何路径。
ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
LOG_DIR = ROOT_DIR / "logs"

# Claude Code 域名预检请求发往的官方域名，也是本机服务冒充的域名。
OFFICIAL_HOST = "api.anthropic.com"
# 冒充官方域名的 HTTPS 监听端口。
STUB_PORT = 443
CONSOLE_HOST = "127.0.0.1"
# 控制台端口。按用户要求不用 10000 以内的端口。
CONSOLE_PORT = 39333

DB_PATH = DATA_DIR / "claude_stub.db"
# 保留窗口之外的请求记录按年归档到这里，每个年份一个文件。
ARCHIVE_DIR = DATA_DIR / "archive"
CERT_DIR = DATA_DIR / "certs"
STATIC_DIR = Path(__file__).parent / "static"

# 控制台“使用说明”“常见问题”两个页面渲染的就是这两个文件，GitHub Pages 文档站也是，内容只有文件里的一份。
README_PATH = ROOT_DIR / "README.md"
QA_PATH = ROOT_DIR / "docs" / "qa.md"
# 文档站生成的网页放在这里，由 .github/workflows/pages.yml 发布。不进仓库。
SITE_DIR = ROOT_DIR / "_site"

# 唯一已配置的规则：WebFetch 抓取网页前的域名预检。
DOMAIN_INFO_PATH = "/api/web/domain_info"
PAGE_SIZE = 50
