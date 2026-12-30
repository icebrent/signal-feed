# Signal Feed

Signal Feed 为人工阅读和 AI 辅助分析提供统一的新闻入口。服务按请求聚合预先配置的 RSS、Atom 和 RDF 订阅源，输出 HTML 或 JSON。它只处理订阅内容，不抓取文章全文，也不调用模型。

在线阅读可打开 [Signal Feed 正式站](https://signal-feed-beta.vercel.app/)。[健康检查](https://signal-feed-beta.vercel.app/health) 只检查服务是否可用，不请求上游订阅源。

## 安装与运行

使用 Python 3.11 或更高版本。在项目根目录用 PowerShell 执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
uvicorn app.main:app --reload
```

打开 [本地首页](http://127.0.0.1:8000/)。在同一虚拟环境中执行 `python -m pytest` 运行离线测试。

首次运行可先访问 [健康检查](http://127.0.0.1:8000/health)，再用 [最近 6 小时的 InsideEVs 新闻](http://127.0.0.1:8000/api/feed?hours=6&source=insideevs) 查看 JSON。前者只检查本地服务，后者会按需访问外部订阅源。

## 主要功能与接口

| 请求 | 结果 |
| --- | --- |
| `GET /` | 服务端渲染的文章列表，显示时间范围、文章数与来源可用性 |
| `GET /api/feed` | JSON，包含 `generated_at`、`window_hours`、`count`、`sources` 和 `items` |
| `GET /api/sources` | 列出来源 ID、名称、地址和配置状态，不访问上游 |
| `GET /health` | 返回 `{"status":"ok"}`，仅表示服务可响应，不检查上游 |

首页和聚合接口支持以下查询参数。

- `hours` 为 1 到 168 的整数，默认 24。时间窗口从请求时刻向前计算。缺少有效发布时间的文章不进入结果。
- `source` 接受一个或多个以逗号分隔的来源 ID，省略时查询全部来源。未知 ID 返回 HTTP 422。

```text
/api/feed
/api/feed?hours=6
/api/feed?hours=48&source=insideevs
/api/feed?source=insideevs,eetimes-japan
```

时间戳使用带 UTC 偏移的 ISO 8601 格式。部分来源失败时仍返回其他结果，通过 `sources.success`、`sources.failed` 和 `sources.failures` 查看详情。

## 订阅源

来源由 [app/sources.py](app/sources.py) 维护，客户端不能提交任意订阅地址。部署前请检查列表，`/api/sources` 会展示订阅地址，请勿加入带凭据或私人令牌的链接。

| 来源 ID | 名称 | 订阅地址 |
| --- | --- | --- |
| `36kr-japan` | 36Kr Japan | https://36kr.jp/feed/ |
| `eetimes-japan` | EE Times Japan | https://rss.itmedia.co.jp/rss/2.0/eetimes.xml |
| `merkmal` | Merkmal | https://merkmal-biz.jp/feed |
| `insideevs` | InsideEVs | https://insideevs.com/rss/news/all/ |
| `nikkei-xtech` | 日経クロステック | https://xtech.nikkei.com/rss/index.rdf |
| `gizmodo-japan` | ギズモード・ジャパン | https://www.gizmodo.jp/feed/index.xml |
| `response-technology` | レスポンス（自動車テクノロジー） | https://response.jp/rss/technology.rdf |
| `z-it-hottopics` | Z+IT HotTopics | https://www.sbbit.jp/rss/HotTopics.rss |
| `smart-mobility-jp` | スマートモビリティJP | https://smart-mobility.jp/_rss/rss20.xml |
| `autonomous-driving-lab` | 自動運転ラボ | https://jidounten-lab.com/feed |

## 技术架构

[FastAPI 入口](app/main.py) 校验参数，[聚合模块](app/feeds.py) 并发获取所选来源、解析并统一字段，再按时间窗口筛选和去重，生成 HTML 或 JSON。每个来源有 15 秒的请求与处理时限，响应体上限为 5 MiB。

## 构建与部署

### Vercel

关联 GitHub 仓库时使用仓库根目录和 FastAPI 框架。[pyproject.toml](pyproject.toml) 指定入口 `app.main:app`，路由由应用直接处理。[vercel.json](vercel.json) 将函数最长运行时间设为 30 秒，并排除测试、虚拟环境和本地生成文件。无需配置应用环境变量或数据库。

使用实际部署域名验证以下路径。先检查健康状态与来源配置，再核对首页和聚合结果。

```text
https://<deployment-host>/health
https://<deployment-host>/api/sources
https://<deployment-host>/
https://<deployment-host>/api/feed?hours=24
```

### Docker 与独立 Python 服务

[Dockerfile](Dockerfile) 使用非特权用户运行，容器监听 8000 端口。

```powershell
docker build -t signal-feed .
docker run --rm -p 8000:8000 signal-feed
```

在提供 `PORT` 环境变量的 Unix 宿主中，安装项目后可用以下命令启动。

```sh
uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
```

## 数据存储及隐私

服务向配置的上游发起请求。进程内缓存有效期为 5 分钟，重启或冷启动后清空，不同实例之间不共享。无需持久卷、数据库、Redis 或任务队列。应用日志只记录请求方法、路由模板、状态码、耗时和来源处理情况，关闭 HTTPX 请求明细和 Uvicorn 默认访问日志。参数错误不回显输入。部署平台的日志留存由平台配置决定。

订阅列表和 feed_url 公开可读，只能配置公开 HTTPS 地址，禁止凭据、查询串、片段和非标准端口。每次抓取最多跟随 3 次同主机 HTTPS 跳转，逐跳执行相同限制。不要在路径中放入秘密或使用私人订阅。文章链接仅保留有效 HTTP(S) 地址，移除片段和常见凭据参数。无效链接返回 null，首页只展示标题。第三方正文和链接仍属于外部内容，参数过滤不能识别所有敏感数据。

## 项目状态

目前支持按请求获取、解析、筛选、去重和展示订阅内容。尚未实现定时调度、跨请求已读记录、非订阅源适配、主题筛选、用户账户和模型分析。

## 许可证

本项目的原创代码采用 [MIT License](LICENSE)。第三方依赖沿用各自的许可。订阅源提供的文章、摘要和图片不在本项目的 MIT 授权范围内。
