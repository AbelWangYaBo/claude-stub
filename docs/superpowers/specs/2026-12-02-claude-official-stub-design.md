# Claude Code 官方请求本地桩与流量台账

- 日期：2026-12-02
- 状态：已实现，全部验证通过，包括 hosts 直连路径。见 11 节
- 位置：独立项目（Python 3.12，依赖用 uv 管理），包名 `claude_stub`

## 1. 背景与目标

Claude Code 的 WebFetch 在抓取任何网页之前，会先问 `api.anthropic.com` 目标域名是否在黑名单里。本机连不上这个主机，检查失败，WebFetch 对所有网址都报错：

> Unable to verify if domain astral.sh is safe to fetch. This may be due to network restrictions or enterprise security policies blocking claude.ai.

目标：

1. WebFetch 恢复可用，不依赖对 Anthropic 的网络访问。
2. Claude Code 发往 `api.anthropic.com` 的每个请求和返回都完整入库，能看清它做了什么。
3. 网页上按天看请求类型和次数，翻请求日志。
4. Claude 想抓取的网站入库，默认放行，可以在网页上改成拦截。

范围只有 `api.anthropic.com` 一个域名。做法和 Windows 上一样：改 hosts，把域名指到本机，本机起服务应答。

## 2. 已核实的事实

前三条来自对本机 Claude Code 2.1.332（npm 安装，原生 arm64 二进制）代码的阅读，第四条是本机实测。第 3 条的信任链路尚未端到端验证，是实现的第一步。

1. 域名预检是 `GET https://api.anthropic.com/api/web/domain_info?domain=<主机名>`，带 `User-Agent` 头，超时 10 秒。响应 `200` 且响应体 `can_fetch` 为 `true` 才放行；`200` 但不是 `true` 时报 "Claude Code is unable to fetch from <域名>"；其它状态或连接失败时报上面那条错。
2. settings 里已有的 `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` 不影响这个检查。
3. `NODE_EXTRA_CA_CERTS=<PEM 文件>` 里的证书会被追加进 Claude Code 验证官方域名用的信任列表。
4. 普通用户绑定 `127.0.0.1:443` 会被拒绝，绑定 `0.0.0.0:443` 可以。绑定前把 `IP_BOUND_IF` 设成 `lo0`，监听就只接受回环连接。回环连接能到达已实测；外部连接进不来依据的是这个选项的语义，没有从另一台机器验证过。

## 3. 非目标

- 不代理、不记录 Claude Code 发往其它任何主机的流量，包括其它官方域名。
- 不重定向其它官方域名。
- 不按 URL 路径做拦截规则，不做通配符或子域名匹配。
- 控制台不做登录，只监听 127.0.0.1。
- 不做开机自启或后台守护，服务在前台运行。
- 不做开机自启或后台守护。
- 不主动联网更新 Claude Code 的相关信息。域名或返回格式变了，需要改代码。

## 4. 架构

```
/etc/hosts       127.0.0.1  api.anthropic.com

Claude Code ──TLS，SNI=api.anthropic.com──▶ 127.0.0.1:443   stub（FastAPI，自签证书）
                                              ├─ GET /api/web/domain_info → {"can_fetch": true 或 false}
                                              └─ 其它方法和路径 → 404
                                              每个请求和返回写入 SQLite

浏览器 ──▶ http://127.0.0.1:39333   console（FastAPI）：按天统计、请求日志、网站开关
```

| 端口 | 协议 | 职责 |
|---|---|---|
| 443 | HTTPS，自签证书，只接受回环连接 | 冒充 `api.anthropic.com` |
| 39333 | HTTP，127.0.0.1 | 控制台网页和 JSON 接口 |

一个进程，两个监听，一条命令启动。

## 5. 组件

```
claude_stub/
  __init__.py
  __main__.py     启动入口：日志、证书、443 套接字、起两个监听
  config.py       官方域名、端口、路径、已配置规则
  stub.py         443 的 FastAPI 应用
  console.py      39333 的 FastAPI 应用
  pages.py        控制台的文档页面：把 Markdown 文件渲染成网页
  maintenance.py  后台维护：请求记录的数量上限
  logging_setup.py 日志配置
  db.py           引擎、模型、读写函数
  certs.py        证书生成
  static/index.html
  tests/          pytest 测试
alembic/          数据库迁移
alembic.ini
data/             运行数据：数据库和证书
logs/app.log      沿用现有日志
```

### 5.1 stub（443）

已配置的规则只有一条，对应报错里的那个请求：

| 方法 路径 | 行为 |
|---|---|
| `GET /api/web/domain_info` | 把 `domain` 参数里的主机入库，返回 `200 {"can_fetch": <未拦截>}` |

其它任何方法和路径返回 `404 {"error": "not configured"}`。每个请求和返回都完整写入数据库。

### 5.2 console（39333）

| 方法 路径 | 用途 | 返回 |
|---|---|---|
| `GET /api/days` | 最近 30 天里有记录的日子，日期降序 | `[{date, total, types}]` |
| `GET /api/stats?date=` | 某天按请求类型汇总，按次数降序 | `{date, total, types: [{rtype, count}]}` |
| `GET /api/sites?search=&page=` | 网站列表，按最近发现降序，每页 100 条 | `{total, page, page_size, items: [{host, blocked, first_seen_at, last_seen_at, check_count}], site_total, blocked_total}` |
| `PUT /api/sites/{host}` | 设置是否拦截，网站不存在则新建 | 请求体 `{"blocked": true}`，返回该网站 |
| `GET /api/requests?date=&rtype=&domain=&page=` | 请求日志，时间降序，不含头和体，每页 50 条 | `{total, items}` |
| `GET /api/requests/{id}` | 单条完整记录，含请求和返回的头、体 | 该记录 |
| `GET /` | 账本页 | HTML |
| `GET /readme` | 使用说明：把 `README.md` 渲染成网页 | HTML |
| `GET /qa` | 常见问题：把 `docs/qa.md` 渲染成网页 | HTML |

`date` 缺省为当天。`types` 是当天不同 `rtype` 的个数。`search` 按主机名做不区分大小写的子串匹配，`rtype` 和 `domain` 是精确匹配。`check_count` 是该主机被预检查询过的累计次数。

### 5.3 控制台网页

控制台有三个页面，顶部导航可以互相跳转：账本 `/`、使用说明 `/readme`、常见问题 `/qa`。

后两个页面把仓库里的 `README.md` 和 `docs/qa.md` 渲染成网页，内容只有文件里的一份，改了文件刷新即可。Markdown 渲染用 `markdown-it-py`：表格渲染成表格，源文件里的原生 HTML 一律转义。

账本页是一个静态页面，原生 JavaScript，不需要构建，跟随系统的浅色或深色外观。三个页面共用它的样式，样式只写在账本页一处。顶部是日期选择（前一天、日期输入、后一天、刷新）和一个标题区：大号日期与星期，右侧四个数字是当日请求、请求类型、网站、拦截中。

下面四块内容：

1. **按天**：最近 30 天里有记录的日子，列为日期、请求数、类型数，带表头。点一行，请求类型和请求日志切换到那一天。
2. **请求类型**：所选日期的类型、次数、占比条。
3. **请求日志**：所选日期的记录，列为时间、类型、被查询的域名、结果、耗时，分页。结果是预检的放行或拦截，其它请求显示状态码。点一行展开完整的请求和返回。
4. **网站**：不分日期，列出全部网站，列为主机、被查询次数、首次发现、最近发现、放行或拦截的开关，可按主机名搜索。

### 5.4 证书（`data/certs/`）

- 自签 CA：首次运行时生成，RSA 2048，有效期 10 年。
- 叶证书：每次启动重新生成，SAN 为 `api.anthropic.com`，有效期 825 天，连 CA 链一起交给 443 监听。

### 5.5 长期运行

要求是不间断运行 30 年、不做维护也能正常使用。会随时间出问题的地方和做法：

| 问题 | 做法 |
|---|---|
| 证书过期 | CA 有效期 40 年，叶证书 35 年，叶证书每次启动重新签发。CA 剩余有效期不够签一张完整有效期的叶证书时，启动时自动换新，旧的 CA 留在 `ca.pem` 里 |
| 请求记录无限增长 | 最多保留 100 万条。后台每 6 小时检查一次，超出部分从最旧的删起，每批 5000 条 |
| 数据越多查询越慢 | `ts`、`domain` 上有索引；按天的查询用时间范围条件 |
| 网站列表一次全部返回 | 每页 100 条 |
| 网站被查询次数每次都去数请求表 | 次数存在 `sites.check_count` 里 |
| 升级后数据库结构是旧的 | 启动时核对表、列、索引，和模型不一致就拒绝启动 |

### 5.6 数据库

- SQLite，文件 `data/claude_stub.db`，开 WAL。
- 按仓库工程惯例用 SQLAlchemy 管模型、Alembic 管表结构。建表和迁移不放在启动路径里。首次建表由我在部署时执行 `uv run alembic upgrade head`；以后表结构有变更时同样在部署时手动执行。
- 启动时只做只读检查：表不存在就拒绝启动，并提示执行上面那条命令。
- 时间存本地时间，“每天”按本地日历日划分。
- 表结构的每次变更都是一个迁移文件，按 `<表名>_<年月日时分秒>_<描述>.py` 命名。在临时数据库上真的跑迁移的测试保证迁移和模型对得上。

## 6. 数据模型

### sites

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER 主键 | |
| `host` | TEXT，唯一，非空 | 精确主机名，小写 |
| `blocked` | BOOLEAN，非空，默认 0 | 是否拦截 |
| `first_seen_at` | DATETIME，非空 | |
| `last_seen_at` | DATETIME，非空 | |

### requests

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER 主键 | |
| `ts` | DATETIME，非空 | 请求到达的时间 |
| `method` | TEXT，非空 | |
| `path` | TEXT，非空 | 不含查询串 |
| `query` | TEXT | 原始查询串 |
| `domain` | TEXT | `domain_info` 查询的主机名，其它请求为空 |
| `rtype` | TEXT，非空 | 请求类型：`方法 路径` |
| `action` | TEXT，非空 | 这次请求的处理结果，取值见下表 |
| `status` | INTEGER，非空 | 回给 Claude Code 的状态码 |
| `rule` | TEXT | 命中的规则名，例如 `domain_info` |
| `request_headers` | TEXT | JSON |
| `request_body` | TEXT | |
| `response_headers` | TEXT | JSON |
| `response_body` | TEXT | |
| `req_bytes` | INTEGER | 请求体字节数 |
| `resp_bytes` | INTEGER | 响应体字节数 |
| `duration_ms` | INTEGER | |
| `error` | TEXT | 处理过程中的异常 |

`action` 的取值：

| `action` | 含义 |
|---|---|
| `allowed` | 预检放行，返回 `can_fetch: true` |
| `blocked` | 预检拦截，返回 `can_fetch: false` |
| `stub` | 命中规则但没有放行或拦截的结论：缺 `domain` 回 400，数据库故障回 500 |
| `not_configured` | 没有配置规则，返回 404 |

## 7. 策略

- 网站来自 `domain_info` 的 `domain` 参数。新网站一律放行。
- 拦截按精确主机名匹配，只影响预检结果：放行返回 `can_fetch: true`，拦截返回 `can_fetch: false`，Claude Code 随即报 "Claude Code is unable to fetch from 主机"。
- 拦截不涉及任何网络层面的阻断。
- Claude Code 对预检通过的域名缓存 5 分钟，被拦截或检查失败的不缓存。所以控制台里的记录数不是 WebFetch 的调用次数；把一个域名改成拦截后，已经在缓存里的会话要等缓存过期或新开会话才生效，改回放行则下一次抓取就生效。出处是官方文档 <https://code.claude.com/docs/en/data-usage#webfetch-domain-safety-check>。模型仍然可以用别的工具抓同一个网页，例如环境里的 `web_reader` 或 Bash 中的 `curl`。验证时观察到过：WebFetch 被拦后，模型改用 `web_reader` 抓到了页面。

## 8. 日志

- 数据库是完整记录，请求和返回的头和体都在 `requests` 表里。
- `logs/app.log` 由 `claude_stub/logging_setup.py` 里的 `setup_logging` 配置（按天轮转，保留 3 年），每个请求写一行摘要，同时打到控制台。

## 9. 系统上需要改的两处

1. `/etc/hosts` 增加一行，需要 sudo，由你执行，执行后刷新 DNS 缓存：

   ```
   127.0.0.1	api.anthropic.com
   ```

   对应的命令（重复执行不会产生重复行）：

   ```
   grep -q 'api.anthropic.com' /etc/hosts || echo '127.0.0.1 api.anthropic.com' | sudo tee -a /etc/hosts
   sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
   ```

   状态：已执行。2026-12-03 核对过 `/etc/hosts` 里有这一行，系统解析器返回 `127.0.0.1`。

2. `~/.claude/settings.json` 的 `env` 增加一项，让 Claude Code 信任本地证书。路径按项目实际位置填写：

   ```
   "NODE_EXTRA_CA_CERTS": "<项目>/data/certs/ca.pem"
   ```

   状态：已执行。

启动命令：

```
uv run python -m claude_stub     # 前台运行，Ctrl-C 停止
```

## 10. 错误处理

- 桩接口里数据库读写失败：回 500，Claude Code 按预检失败处理，错误写进日志。
- 443 被占用或无法绑定、数据库未建表、证书生成失败：拒绝启动，给出原因。

## 11. 测试与验收

### 自动化测试（pytest）

`uv run pytest -q`，共 47 个用例。桩接口和控制台用 ASGI 直调加临时数据库。TLS 监听在临时端口上起真实的服务，测试里证书的主机名用 `localhost`。

- 存储：新建和更新网站；拦截开关；按类型汇总；按天列表；筛选和分页；完整记录；建表检查。
- 证书：CA 只生成一次；叶证书每次重新生成；私钥权限 0600；叶证书由 CA 签发且 SAN 是指定主机名。
- 桩接口：新网站放行并完整记录；已拦截返回 `can_fetch: false`；缺 `domain` 回 400；其它请求记录后回 404；数据库故障回 500 并写日志。
- 控制台：首页可访问；按天和按类型汇总；日志列表和详情；网站搜索和拦截开关。
- TLS 监听：套接字限定在 `lo0`；用 CA 校验证书能拿到应答；只信任系统证书库的客户端被拒绝。
- 启动入口：hosts 已生效时不提醒，没生效时给出修复命令。
- 文档页：两个页面的内容、页面间跳转、共用账本页的样式、表格渲染、原生 HTML 转义。
- 长期运行：证书覆盖 30 年、有效期不够的 CA 会被换掉；只保留最新的请求记录、分批删除、低于上限不删；按天查询走索引；结构和模型的核对；迁移在临时数据库上真的跑一遍。

### 验收结果（2026-12-03）

以下都已在本机实测通过：

1. `curl --resolve api.anthropic.com:443:127.0.0.1 --cacert data/certs/ca.pem 'https://api.anthropic.com/api/web/domain_info?domain=astral.sh'` 返回 `{"can_fetch": true}`，不信任 CA 时被拒绝。`--resolve` 的作用等同 hosts 那一行。
2. `claude -p` 让 Claude Code 用 WebFetch 抓取 `https://astral.sh`，拿到了页面标题，预检请求入库。
3. 在控制台把 `astral.sh` 改为拦截，重跑第 2 步，WebFetch 返回 "Claude Code is unable to fetch from astral.sh"，记录为 `blocked`。改回放行后恢复。
4. 网页用无头 Chrome 走调试协议点了交互，全部通过。最初 12 项；加上文档页面后重跑 23 项，包括账本页原有交互、两个文档页的内容和样式、三个页面间的跳转、窄屏下没有横向溢出。

控制台端口最初用 8789，验收后按用户要求改为 39333。改后重新跑了测试（24 passed），并启动确认监听在 443 和 39333、8789 不再监听、新端口上网页和接口可用。

第 2、3 步最初跑的时候 hosts 还没改，用的是临时的 `HTTPS_PROXY` 转发器把 `api.anthropic.com:443` 引到本机。

用户改完 hosts 后，2026-12-03 又在直连路径上重跑了第 2、3 步：环境里不设 `NODE_EXTRA_CA_CERTS`，只靠 `settings.json`，WebFetch 成功，预检入库；拦截后 WebFetch 返回 "Claude Code is unable to fetch from astral.sh"，记录为 `blocked`。

## 12. 假设与取舍

1. **只重定向 `api.anthropic.com`**。Claude Code 发往其它官方域名的请求不经过本地，也不记录。
2. **“网站”指预检查询过的主机名**。拦截只影响 WebFetch 的预检结果。
3. **控制台在 `http://127.0.0.1:39333`**，无登录。端口按用户要求取 10000 以上的不常用端口。桩的 443 是 Claude Code 请求里写死的，换不了。
4. **数据库用 SQLite 加 SQLAlchemy 和 Alembic**，首次建表已在部署时执行。
5. **服务在前台运行**，不做开机自启。
6. **请求和返回的体完整入库**，不截断，不清理。
7. **hosts 的改动对本机所有程序生效**，浏览器访问 `api.anthropic.com` 也会到本机。

## 13. 风险

1. **Claude Code 2.1.332 接受 `NODE_EXTRA_CA_CERTS`，已实测**。代理路径和 hosts 直连路径都验证过。如果直连时不接受，备选是把 CA 加进系统钥匙串。那会改动系统级信任设置，到时先征求意见。
2. **服务没在运行时，WebFetch 的报错会回来**，只是失败得更快。
3. **Claude Code 升级后可能换域名或改返回格式**。域名在 `config.py` 一处，证书每次启动按它生成，hosts 需要同步修改。
4. **数据库只增不减**。按目前的流量规模不是问题，需要时再加清理。

## 14. 独立项目

2026-12-03 从原来的混合目录里拆出来，成为独立项目，依赖用 uv 管理。包不再依赖项目外的任何模块。旧数据库用 `sqlite3` 的在线备份取一份一致的副本带过来，在副本上执行迁移，原有记录保留，被查询次数按请求记录回填。

## 15. 大规模数据实测（2026-12-03）

临时数据库里写入 100 万条请求（保留上限）和 5000 个网站：

| 操作 | 耗时 |
|---|---|
| 当日汇总，一天 1 万条 | 2.3 毫秒 |
| 请求日志第 1 页 | 1.0 毫秒 |
| 请求日志第 200 页 | 1.1 毫秒 |
| 按天列表 | 120 毫秒 |
| 网站列表一页、搜索、切换拦截 | 各约 1 毫秒 |
| 清理 80 万条 | 44 秒 |

数据库文件在上限处是 324 MB，清理后不会变小，空间由新记录复用。
