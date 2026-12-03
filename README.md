# claude-stub

本机自用的工具：Claude Code 发往 `api.anthropic.com` 的请求由本机应答，并完整入库。

原理和常见问题在 `docs/qa.md`。控制台里的“使用说明”“常见问题”两个页面，以及 GitHub Pages 上的文档站，渲染的都是本文件和它，内容只有文件里这一份。文档站在 <https://abelwangyabo.github.io/claude-stub/>。设计文档在 `docs/superpowers/specs/2026-12-02-claude-official-stub-design.md`。

下文里的 `<项目路径>` 指这个项目所在的目录。

## 解决什么问题

Claude Code 的 WebFetch 在抓取网页之前，会先问官方这个域名能不能抓：

```
GET https://api.anthropic.com/api/web/domain_info?domain=<主机名>
```

官方返回 `200` 且响应体里 `can_fetch` 为 `true`，它才继续抓。本机连不上 `api.anthropic.com`，这一步失败，WebFetch 报错：

```
Unable to verify if domain astral.sh is safe to fetch. This may be due to network restrictions or enterprise security policies blocking claude.ai.
```

本工具让本机冒充 `api.anthropic.com` 来回答这个问题：预检一律返回 `{"can_fetch":true}`，除非在控制台把这个网站设为拦截。发到本机的每个请求和返回都写进 SQLite，可以在网页上翻看。

## 工作方式

| 端口 | 用途 | 说明 |
|---|---|---|
| `443` | 冒充 `api.anthropic.com` | Claude Code 的预检请求写死走 `https` 的 443，换不了。用 `IP_BOUND_IF` 绑定在回环网卡 `lo0` 上 |
| `39333` | 控制台 | 见 `CONSOLE_PORT`，只监听 `127.0.0.1` |

1. `/etc/hosts` 把 `api.anthropic.com` 指到 `127.0.0.1`，Claude Code 的预检请求就发到本机的 443。
2. 443 上是本工具的桩接口，用自签证书冒充该域名。Claude Code 通过环境变量 `NODE_EXTRA_CA_CERTS` 信任本机证书。
3. 桩接口把每个请求和返回写进 `data/claude_stub.db`，然后应答。

桩接口只配置了一条规则：

| 请求 | 应答 |
|---|---|
| `GET /api/web/domain_info` | `200`，响应体 `{"can_fetch":true}`。该网站被拦截时是 `{"can_fetch":false}` |
| `GET /api/web/domain_info` 但没带 `domain` | `400`，响应体 `{"error":"missing domain"}` |
| 其它任何方法和路径 | `404`，响应体形如 `{"error":"not configured","method":"POST","path":"/api/other"}` |

## 长期运行

这个工具按“不间断运行 30 年、不做维护也能正常使用”来做。会随时间出问题的地方和对应的做法：

| 会出问题的地方 | 做法 |
|---|---|
| 证书过期 | CA 有效期 40 年，叶证书 35 年，叶证书每次启动重新签发。CA 的剩余有效期不够时，启动时自动换一个新的，旧的留在信任文件里，已有的 Claude Code 会话不用重开 |
| 请求记录越积越多 | 主库只保留最近两年，更早的按年归档成独立文件。后台每 6 小时检查一次。某一年的记录在它结束两年后的 1 月 1 日归档，第一次是 2028-01-01 |
| 数据越多查询越慢 | `ts` 和 `domain` 上有索引，按天的查询用时间范围条件，能走上索引 |
| 网站多了列表变慢 | 网站全部保留在一张表里，不分表，也没有数量上限。`last_seen_at` 和 `blocked` 上有索引，列表按“最近发现”分页，每页 `100` 条，见 `SITES_PAGE_SIZE` |
| 数网站总数要扫整张表 | 总数和被拦截数记在 `counters` 表里，由触发器自动增减。读一个数是常数时间 |
| 网站多了搜索变慢 | 搜索要把全部主机名扫一遍，躲不掉。网站到千万个时一次要几秒到十几秒，等待期间页面显示“搜索中…”，先发后到的旧结果不会覆盖新结果 |
| 统计越来越慢 | 只统计主库里的记录，也就是最近两年 |
| 升级后数据库结构还是旧的 | 启动时核对表、列、索引。和代码不一致就拒绝启动，并提示执行升级命令 |
| 日志文件越积越多 | 按天轮转，保留 3 年 |

2026-12-03 用 100 万条请求和 5000 个网站实测：

| 操作 | 耗时 |
|---|---|
| 当日汇总，一天有 1 万条 | 2.3 毫秒 |
| 请求日志第 1 页 | 1.0 毫秒 |
| 请求日志第 200 页 | 1.1 毫秒 |
| 按天列表 | 120 毫秒 |
| 网站列表一页、搜索、切换拦截 | 各约 1 毫秒 |
| 把一整年的 60 万条归档 | 5.3 秒，在后台进行 |

归档之后主库文件不会变小，空出来的空间会被新记录复用，所以主库的大小不会超过两年的数据量。100 万条时主库是 324 MB。

同一天用 1000 万个网站实测，机器空闲时：

| 操作 | 耗时 |
|---|---|
| 网站列表第 1 页，含总数 | 6 毫秒 |
| 网站列表第 2 页 | 1 毫秒 |
| 统计网站总数和被拦截数 | 0.4 毫秒 |
| 预检时记下网站（已有的网站 / 新网站） | 7.5 / 2.1 毫秒 |
| 切换拦截 | 3.2 毫秒 |
| 网站列表最后一页，第 10 万页 | 3.3 秒 |
| 搜索，命中全部 1000 万个 | 7 秒 |
| 搜索，命中 1 个 | 10.5 秒 |

机器忙的时候（平均负载 5 左右）重测，搜索 10 到 23 秒，最后一页 9 秒。两种情况下结果都和直接用 SQL 查出来的一致，没有报错。

## 首次使用

### 1. 把官方域名指到本机（需要 sudo）

```
grep -q 'api.anthropic.com' /etc/hosts || echo '127.0.0.1 api.anthropic.com' | sudo tee -a /etc/hosts
sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
```

重复执行不会产生重复行。改完后本机所有程序访问 `api.anthropic.com` 都会到本机。

### 2. 建表

```
uv sync
uv run alembic upgrade head
```

表结构由 Alembic 管理。服务不会在启动时自己建表或改表。

### 3. 让 Claude Code 信任本机证书

在 `~/.claude/settings.json` 的 `env` 里加一项，路径写本项目的实际位置：

```
"NODE_EXTRA_CA_CERTS": "<项目路径>/data/certs/ca.pem"
```

证书在服务第一次启动时生成。

## 升级到新版本

拿到新代码后执行下面两行，然后重启服务：

```
uv sync
uv run alembic upgrade head
```

表结构的每一次变更都是一个迁移文件，在 `alembic/versions/` 里。忘了执行升级也不要紧：服务启动时会核对数据库结构，不一致就拒绝启动，日志里会写 `数据库结构和代码不一致，先执行：uv run alembic upgrade head`，退出码是 `2`。

## 日常使用

```
uv run python -m claude_stub
```

前台运行，`Ctrl-C` 停止。启动后日志里有这几行，`<项目路径>` 处是实际路径：

```
桩接口已就绪：https://api.anthropic.com （本机 443 端口）
控制台：http://127.0.0.1:39333
Claude Code 需要这个环境变量才会信任本机证书：NODE_EXTRA_CA_CERTS=<项目路径>/data/certs/ca.pem
```

每收到一个请求，再加一行：

```
2026-12-03 09:44:48 | INFO   | claude_stub.stub | GET /api/web/domain_info -> 200 domain=astral.sh allowed
```

## 控制台

服务运行时打开 <http://127.0.0.1:39333>。页面标题是“本地桩账本”，顶部导航可以在三个页面之间切换：账本、使用说明、常见问题。

账本页从上到下：

| 区块 | 内容 |
|---|---|
| 标题区 | 大号日期和星期。右侧四个数字：当日请求、请求类型、网站、拦截中 |
| 切换日期 | 前一天、日期输入、后一天，以及“刷新” |
| 按天 | 最近 30 天里有记录的日子，每天一行：日期、请求数、类型数。点一行，请求类型和请求日志切到那一天 |
| 请求类型 | 所选日期里每种请求的次数和占比条 |
| 请求日志 | 所选日期的记录：时间、类型、域名、结果、耗时。点一行展开完整的请求和返回。每页 `50` 条 |
| 网站 | 出现过的主机：查询次数、首次发现、最近发现、放行或拦截的开关。可以按主机名搜索，等待期间显示“搜索中…”。每页 `100` 条，超过一页时出现翻页 |

“拦截”是什么意思、为什么同一个域名不会每次都出现，见 `docs/qa.md`。

## 目录

| 位置 | 内容 |
|---|---|
| `claude_stub/__main__.py` | 启动入口：核对数据库结构、生成证书、绑定 443、起两个监听和后台维护 |
| `claude_stub/config.py` | 常量 |
| `claude_stub/server.py` | 绑定 443 套接字，把两个监听和后台维护放在一起运行 |
| `claude_stub/stub.py` | 冒充官方域名的桩接口 |
| `claude_stub/console.py` | 控制台的接口 |
| `claude_stub/pages.py` | 控制台里的文档页面：把 Markdown 文件渲染成网页 |
| `claude_stub/docs_site.py` | 文档站：把 `README.md` 和 `docs/qa.md` 渲染成静态网页，发布到 GitHub Pages |
| `claude_stub/static/index.html` | 账本页。三个页面共用的样式也写在这里 |
| `claude_stub/db.py` | 模型和读写函数 |
| `claude_stub/maintenance.py` | 后台维护：把保留窗口之外的请求记录按年归档 |
| `claude_stub/certs.py` | 生成自签 CA 和叶证书 |
| `claude_stub/logging_setup.py` | 日志配置 |
| `claude_stub/tests/` | 测试 |
| `alembic/`、`alembic.ini` | 表结构迁移 |
| `.github/workflows/pages.yml` | 推送到 GitHub 后生成并发布文档站 |
| `docs/qa.md` | 常见问题 |
| `data/archive/` | 按年归档的请求记录，每个年份一个文件 |

## 配置项

路径和端口在 `claude_stub/config.py`：

| 常量 | 值 | 含义 |
|---|---|---|
| `OFFICIAL_HOST` | `api.anthropic.com` | 要冒充的官方域名 |
| `STUB_PORT` | `443` | 桩接口的监听端口 |
| `CONSOLE_HOST` | `127.0.0.1` | 控制台的监听地址 |
| `CONSOLE_PORT` | `39333` | 控制台的监听端口 |
| `DOMAIN_INFO_PATH` | `/api/web/domain_info` | 唯一配置了规则的路径 |
| `PAGE_SIZE` | `50` | 请求日志每页条数 |
| `DB_PATH` | `data/claude_stub.db` | 数据库文件 |
| `CERT_DIR` | `data/certs` | 证书目录 |
| `STATIC_DIR` | `claude_stub/static` | 网页文件目录 |
| `SITE_DIR` | `_site` | 文档站生成的网页，不进仓库 |

其它常量在各自的模块里：

| 常量 | 值 | 位置 | 含义 |
|---|---|---|---|
| `SITES_PAGE_SIZE` | `100` | `claude_stub/db.py` | 网站列表每页条数 |
| `ARCHIVE_DIR` | `data/archive` | `claude_stub/config.py` | 归档文件所在的目录 |
| `INTERVAL_SECONDS` | `21600` | `claude_stub/maintenance.py` | 后台维护的间隔，单位秒 |
| `CA_DAYS` | `14600` | `claude_stub/certs.py` | CA 的有效期，单位天 |
| `LEAF_DAYS` | `12775` | `claude_stub/certs.py` | 叶证书的有效期，单位天 |

## 数据

### `data/claude_stub.db`

SQLite 文件，三张表：

- `sites`：出现过的网站。列是 `id`、`host`、`blocked`、`check_count`、`first_seen_at`、`last_seen_at`。`blocked` 为 `1` 表示拦截。`check_count` 是被预检查询过的累计次数。
- `requests`：到达桩接口的每个请求，连同回给它的响应。`domain` 是预检查询的主机名。`request_headers`、`request_body`、`response_headers`、`response_body` 是完整内容。`action` 是处理结果：

| `action` | 含义 |
|---|---|
| `allowed` | 预检放行 |
| `blocked` | 预检拦截 |
| `stub` | 命中规则但没有放行或拦截的结论：缺 `domain` 回 `400`，数据库故障回 `500` |
| `not_configured` | 没有配置规则，回 `404` |

`requests` 表上，`ts` 和 `domain` 各有一个索引：`ix_requests_ts`、`ix_requests_domain`。`sites` 表上，`host` 是唯一索引，`blocked` 和 `last_seen_at` 各有一个索引：`ix_sites_blocked`、`ix_sites_last_seen_at`。

- `counters`：网站数量的计数器，两行。`sites_total` 是网站总数，`sites_blocked` 是其中被拦截的数量。它们由 `sites` 表上的三个触发器自动增减：往 `sites` 里插入或删除行、改 `blocked`，计数器都跟着变，手工用 SQL 改也一样。

时间存本地时间。

### 请求记录的保留和归档

主库里的 `requests` 只保留最近两年。以 2026 年为例，保留 2025-01-01 到现在的。

更早的记录按整年搬到 `ARCHIVE_DIR` 下，每个年份一个文件，比如 `requests-2024.db`。归档文件的表结构和主库的 `requests` 一样，用任何 SQLite 工具都能打开。

搬移由后台维护完成，每 `INTERVAL_SECONDS` 秒检查一次。所以某一年的记录在它结束两年后的 1 月 1 日归档：2026 年的记录整个 2027 年都留在主库里，到 2028-01-01 这天归档到 `requests-2026.db`。记录从 2026 年 12 月开始记，所以这是第一次归档。先写归档，再删主库。重复执行是安全的：中途被打断，下一次会接着做完，不丢行，也不会重复。归档了哪些年份、各多少条会写进日志。

控制台只显示主库里的记录，也就是最近两年。归档文件里的记录不在控制台里。

网站的 `check_count` 存在 `sites` 表里，请求记录归档后次数不会变。网站没有数量上限，也不归档。

### `data/certs/`

| 文件 | 内容 | 生成时机 |
|---|---|---|
| `ca.pem` | 自签 CA 的证书，`NODE_EXTRA_CA_CERTS` 指向它。换新之后，旧的 CA 也留在里面 | 只在缺失时生成 |
| `ca-key.pem` | CA 的私钥 | 同上 |
| `leaf.pem` | 冒充官方域名用的证书，里面带上了 CA | 每次启动重新生成 |
| `leaf-key.pem` | 叶证书的私钥 | 同上 |

两个私钥文件的权限是 `0o600`，只有本人可读写。CA 有效期 40 年，叶证书 35 年。

CA 的剩余有效期不够再签一张完整有效期的叶证书时，启动时会自动换一个新的，日志里出现“本机 CA 的剩余有效期不够，已换了一个新的”。旧的 CA 留在 `ca.pem` 里，排在新的后面。Claude Code 信任文件里的每一个证书，所以在换新之前启动的 Claude Code 会话不用重开。

### `logs/app.log`

`claude_stub/logging_setup.py` 里的 `setup_logging` 配置的日志：按天午夜轮转，保留 3 年，同时输出到控制台。

## 控制台的接口

| 方法 | 路径 | 参数 | 用途 |
|---|---|---|---|
| `GET` | `/` | | 账本页 |
| `GET` | `/readme` | | 使用说明：渲染 `README.md` |
| `GET` | `/qa` | | 常见问题：渲染 `docs/qa.md` |
| `GET` | `/api/days` | | 最近 30 天里有记录的日子：日期、请求数、类型数 |
| `GET` | `/api/stats` | `date` | 某天的请求数和按类型的次数。`date` 缺省为当天 |
| `GET` | `/api/sites` | `search`、`page` | 一页网站。`total` 是满足搜索条件的总数，`site_total` 和 `blocked_total` 是全部网站的总数和被拦截的数量。`search` 按主机名做不区分大小写的子串匹配，网站多时一次要几秒到十几秒 |
| `PUT` | `/api/sites/{host}` | 请求体 `{"blocked":true}` | 设置是否拦截。网站不存在则新建 |
| `GET` | `/api/requests` | `date`、`rtype`、`domain`、`page` | 请求日志，不含头和体 |
| `GET` | `/api/requests/{request_id}` | | 单条请求的完整记录 |

## 文档站

GitHub Pages 上的文档站只有两个页面：本文件和 `docs/qa.md`，和控制台里的“使用说明”“常见问题”是同一套渲染和样式。没有账本：数据库和证书在 `data/` 下，不进仓库。

每次推送到 `main` 分支，`.github/workflows/pages.yml` 执行下面这条命令并发布：

```
uv run python -m claude_stub.docs_site
```

本地执行同一条命令可以预览，网页生成在 `SITE_DIR`。

## 测试

```
uv run pytest
```

55 个用例，在 `claude_stub/tests/`：

| 文件 | 个数 | 覆盖 |
|---|---|---|
| `test_db.py` | 15 | 网站的新建和更新、被查询次数、拦截开关、并行预检同一个新网站、网站分页和搜索、计数器跟着插入、切换和删除走、列表和总数走索引、搜索分两条语句、按类型汇总、按天列表、筛选和分页、按天查询走索引、结构和模型的核对 |
| `test_certs.py` | 5 | CA 只生成一次、叶证书每次重新生成、私钥权限、叶证书由 CA 签发、证书覆盖 30 年、有效期不够的 CA 会被换掉 |
| `test_stub.py` | 7 | 放行、拦截、缺 `domain`、未配置的路径、数据库故障 |
| `test_console.py` | 4 | 首页、按天和按类型汇总、日志列表和详情、网站搜索、分页和拦截开关 |
| `test_server.py` | 3 | 套接字限定在回环网卡；经真实 TLS 监听拿到应答，不信任 CA 的客户端被拒绝；后台维护随监听一起启动和停止 |
| `test_main.py` | 2 | hosts 生效时不提醒，没生效时给出修复命令 |
| `test_pages.py` | 5 | 文档页：两个页面的内容、页面间跳转、共用账本页的样式、表格渲染、原生 HTML 转义 |
| `test_maintenance.py` | 10 | 保留窗口的起点、整年的记录搬到对应的归档文件、归档里的行完整可读、执行到一半被打断后重跑不丢不重、某年的记录在两年后的 1 月 1 日才归档、窗口内的记录不动、网站的被查询次数不受影响、按间隔重复、单轮失败不影响后续 |
| `test_migrations.py` | 2 | 在临时数据库上真的跑迁移：全新库和带着数据的旧库 |
| `test_docs_site.py` | 2 | 文档站：两个页面之间用相对路径互相链接、样式和控制台相同、没有账本 |

测试用临时数据库和临时目录，不碰 `data/` 下的任何文件。

## 范围

- 只处理 `api.anthropic.com`。Claude Code 发往其它地址的请求不经过本机，也不记录。
- 拦截只影响 WebFetch 的预检，见 `docs/qa.md`。
- 只支持 macOS：443 的监听依赖 macOS 的 `IP_BOUND_IF`。

## 验证情况（2026-12-03）

- TLS 链路：信任本机 CA 的请求拿到应答，不信任的被拒绝。
- 真实的 Claude Code 完成 WebFetch，预检请求入库。拦截开关生效。
- 把旧版本的数据库升级过来：原有的记录都在，被查询次数按请求记录回填。
- 100 万条请求、5000 个网站下的查询耗时，把一整年 60 万条归档的耗时，见“长期运行”。
- 1000 万个网站：各项操作的耗时见“长期运行”。搜索的匹配数、每一页的内容、计数器里的总数和被拦截数，都和直接用 SQL 查出来的一致。
- 浏览器里检查了账本页：两个列表的翻页、搜索、拦截开关、三个页面间的跳转、窄屏下没有横向溢出。
- 搜索变慢时的表现：让一次搜索故意慢 1.5 秒，在它返回之前换一个搜索词。修复之前，慢的那次返回后把新结果覆盖成了旧结果；修复之后不再覆盖，等待期间显示“搜索中…”。
