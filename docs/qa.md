# 常见问题

这个工具的原理，和使用中常见的问题。安装和启动步骤见仓库根目录的 `README.md`。

## 它解决什么问题

**问：WebFetch 为什么报 "Unable to verify if domain ... is safe to fetch"？**

Claude Code 的 WebFetch 在抓取任何网页之前，会先把网页的主机名发给 `api.anthropic.com`，核对它是否在官方的安全黑名单里。本机连不上这个地址，核对失败，WebFetch 就报这个错。

本工具让本机冒充 `api.anthropic.com` 来回答，预检一律通过，除非在控制台里把网站设为拦截。

**问：Claude Code 往官方发了什么信息？**

只发主机名。官方文档的原话是 "Only the hostname is sent, not the full URL, path, or page contents."。本机记录下来的请求也印证了这一点：预检是 `GET /api/web/domain_info?domain=<主机名>`，没有请求体。请求头里有 `user-agent`、`accept`、`accept-encoding`、`host`、`connection`。

**问：官方文档在哪里？**

- 检查做了什么：<https://code.claude.com/docs/en/data-usage#webfetch-domain-safety-check>
- 两种报错的解释：<https://code.claude.com/docs/en/errors>，找 "Claude Code is unable to fetch from a host" 和 "WebFetch domain safety check failed"。

## 为什么需要 hosts 和证书

**问：hosts 把域名指到本机就够了，为什么还要证书？**

hosts 只改变域名解析到哪台机器，不改变请求用的协议。Claude Code 的预检请求写死是 `https://api.anthropic.com/...`，加密由 Claude Code 自己发起，到达本机的第一批字节是 TLS 握手。所以本机必须用一张属于 `api.anthropic.com` 的证书应答，Claude Code 也必须信任签发这张证书的 CA。`NODE_EXTRA_CA_CERTS` 那一项就是告诉它信任本机的 CA。

2026-12-03 用 curl 实测过四种情况：

| 请求 | 本机服务 | 客户端信任证书吗 | 结果 |
|---|---|---|---|
| `http://` | 明文 | 不涉及 | 通 |
| `https://` | 明文 | 不涉及 | 握手失败 |
| `https://` | TLS | 否 | 被拒 |
| `https://` | TLS | 是 | 通 |

**问：桩接口为什么是 443 端口？能换吗？**

不能换。Claude Code 的预检请求写死走 `https` 的 443，hosts 把域名指到本机后，本机必须在 443 上应答。这个监听用 `IP_BOUND_IF` 绑定在回环网卡 `lo0` 上。

**问：控制台为什么是 39333？**

按要求取 10000 以上的不常用端口。这个可以改，见 `README.md` 的“配置项”。

## 日常使用

**问：服务要一直开着吗？没开的时候会怎样？**

要开着。Claude Code 每次需要预检时都会连本机的 443。服务没开时预检失败，WebFetch 报回原来那个错。Claude Code 的其它功能不经过本机，不受影响。

**问：怎么确认整条链路是通的？**

服务运行时执行：

```
curl --cacert <项目路径>/data/certs/ca.pem 'https://api.anthropic.com/api/web/domain_info?domain=example.com'
```

输出 `{"can_fetch":true}` 就是通的。然后在 Claude Code 里让它 WebFetch 一个网页，控制台的“请求日志”里会多出一行。

**问：改了 `NODE_EXTRA_CA_CERTS` 之后，已经在运行的会话要重开吗？**

不用。2026-12-03 实测：一个在改配置之前就启动的会话，之后直接用 WebFetch 成功，桩接口收到了它的预检。

**问：启动日志里出现 “api.anthropic.com 现在解析到 ...，不是本机” 怎么办？**

hosts 没生效。执行 `README.md` 首次使用第 1 步的两行命令，然后重启服务。

**问：启动日志里出现 “数据库还没有建表。先执行：uv run alembic upgrade head” 怎么办？**

`data/claude_stub.db` 里没有表。执行 `README.md` 首次使用第 2 步。这时服务直接退出，退出码是 `2`。

**问：启动日志里出现 “无法监听 443 端口：[Errno 48] Address already in use” 怎么办？**

443 被别的进程占着，常见情况是服务已经在运行。用 `lsof -nP -iTCP:443 -sTCP:LISTEN` 找出占用的进程。

这时服务也会直接退出，退出码是 `1`。

**问：要多久维护一次？**

不用定期维护。这个工具按“不间断运行 30 年、不做维护也能正常使用”来做，具体做了哪些事见 `README.md` 的“长期运行”。

**问：用得久了，记录会不会越来越多、越来越慢？**

不会越来越慢，也不丢数据。主库只保留最近两年的请求记录，更早的按年归档成独立文件，放在 `data/archive/` 下，比如 `requests-2024.db`。后台每 6 小时检查一次有没有要归档的年份。按天的查询走索引。网站全部保留，没有数量上限，列表分页显示。

2026-12-03 用 100 万条请求和 5000 个网站实测：当日汇总 2.3 毫秒，请求日志翻到第 200 页 1.1 毫秒，网站列表约 1 毫秒，按天列表 120 毫秒。把一整年的 60 万条归档用了 5.3 秒。

**问：第一次归档是什么时候？**

2028-01-01。某一年的记录在它结束两年后的 1 月 1 日归档：2026 年的记录整个 2027 年都留在主库里，到 2028-01-01 这天搬进 `data/archive/requests-2026.db`。记录从 2026 年 12 月开始记，所以这是第一次。后台每 6 小时检查一次，这一天里就会做完。

**问：网站到了几百万、几千万个会怎样？**

不会出错，只有搜索变慢。网站不分表也不归档，全部在一张表里。列表翻页、统计总数、切换拦截走的都是索引或计数器，网站再多也是毫秒级。搜索躲不掉，它要把全部主机名扫一遍。

2026-12-03 用 1000 万个网站实测：列表第 1 页 6 毫秒，统计总数 0.4 毫秒，切换拦截 3 毫秒，翻到最后一页（第 10 万页）3 秒。搜索 7 到 11 秒，机器忙的时候 10 到 23 秒。等待期间页面显示“搜索中…”，先发后到的旧结果不会覆盖新结果。各项结果都和直接用 SQL 查出来的一致。

**问：证书会过期吗？**

30 年内不会。CA 有效期 40 年，叶证书 35 年，叶证书每次启动时重新签发。CA 的剩余有效期不够时，启动时会自动换一个新的，日志里会出现“本机 CA 的剩余有效期不够，已换了一个新的”。旧的 CA 会留在 `ca.pem` 里，所以在那之前启动的 Claude Code 会话不用重开。

**问：升级到新版本要做什么？**

拿到新代码后执行 `uv sync` 和 `uv run alembic upgrade head`，然后重启服务。忘了升级数据库也不要紧：服务启动时会核对结构，不一致就拒绝启动，并提示执行升级命令。

## 记录和拦截

**问：为什么同一个域名不会每次都出现？**

Claude Code 自己会缓存预检结果，所以控制台里的记录数不等于 WebFetch 的调用次数。

- **预检通过的域名缓存 5 分钟。** 5 分钟内再抓这个域名下的其它网页，不会再问本机。预检被拦截或检查失败的域名不缓存，下次照常再问。
- **抓回来的网页内容也缓存**，按网址算，默认 15 分钟，可以用环境变量 `CLAUDE_CODE_WEBFETCH_CACHE_TTL_MS` 改。同一个网址在有效期内重复抓，连网页都不会重新请求。

缓存跟着会话走，每个会话各有一份。

2026-12-03 实测过：同一个 Claude Code 进程里连续抓四次 `astral.sh`。第 2 次是同一个网址，第 3 次是同域名的另一个网址，都在 5 分钟内，桩接口没有收到预检。第 4 次在第 1 次预检的 5 分 39 秒之后，桩接口又收到了一次。

依据：

- 域名缓存 5 分钟、拦截和失败不缓存，来自官方文档 <https://code.claude.com/docs/en/data-usage#webfetch-domain-safety-check>，原文是 "Claude Code caches a hostname that passes the check for five minutes, and re-checks a blocked or failed hostname on the next request."
- 网页内容缓存在我查过的官方页面里没有说明。依据是 Claude Code 2.1.332 的代码：默认值是 `900000` 毫秒，可以被 `CLAUDE_CODE_WEBFETCH_CACHE_TTL_MS` 覆盖；它提供给模型的 WebFetch 工具说明里也写着 "Responses are cached for 15 minutes per URL."。

**问：控制台里的记录数代表什么？**

是桩接口收到预检的次数。一个域名在一个会话里 5 分钟内最多出现一次。

**问：“拦截”是什么意思？**

“网站”是预检查询过的主机名，也就是 Claude 想用 WebFetch 抓的域名。新网站默认放行。

把一个网站改成拦截后，预检返回 `{"can_fetch":false}`，Claude Code 的 WebFetch 随即报错：

```
Claude Code is unable to fetch from astral.sh
```

拦截只改预检结果，不做网络层面的阻断。

**问：把网站改成拦截后多久生效？改回放行呢？**

- 改成拦截：如果这次会话在 5 分钟内已经让这个域名通过了预检，要等缓存过期或者新开会话才生效。
- 改回放行：下一次抓取马上生效，因为被拦截的结果不缓存。

**问：拦截之后模型为什么还是抓到了网页？**

因为拦截只挡 WebFetch。模型还能用环境里的别的工具抓同一个网页。2026-12-03 验证时，WebFetch 被拦后，模型报告改用了一个网页读取工具（它称之为 `web_reader`），把页面抓到了。

**问：数据存在哪里？怎么备份，怎么清空？**

都在 `data/` 下：

- 网站和请求记录在 `data/claude_stub.db`。
- 证书在 `data/certs/`。

数据库开着 WAL 模式，新写入先落在 `data/claude_stub.db-wal` 里。所以要备份的话不要只拷 `data/claude_stub.db`，那样拿到的是旧数据。用下面的命令，服务运行时也能用：

```
sqlite3 data/claude_stub.db ".backup <备份路径>"
```

清空所有网站和请求记录：

```
sqlite3 data/claude_stub.db "delete from requests; delete from sites;"
```

清空后所有网站都回到默认放行。网站数量的计数器由触发器维护，清空后自动归零。

主库只保留最近两年的请求记录，更早的在 `data/archive/` 里，见 `README.md` 的“长期运行”。

**问：归档的记录怎么查看？**

控制台只显示主库里最近两年的记录。归档文件可以用任何 SQLite 工具打开：

```
sqlite3 data/archive/requests-2024.db 'select count(*) from requests'
```

这个工具不提供在控制台里翻看归档的功能。

## 范围

**问：它不做什么？**

- 只处理 `api.anthropic.com`。Claude Code 发往其它地址的请求不经过本机，也不记录。
- 拦截只影响 WebFetch 的预检。
- 只支持 macOS：443 的监听依赖 macOS 的 `IP_BOUND_IF`。
