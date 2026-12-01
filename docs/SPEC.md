# 业务接口与发布契约

`POST /substitute` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /substitute/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /substitute/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。

## 斜杠名称（如「灰蓝/Celadon」）

斜杠连接的釉名有两种读法，入口在查询归一阶段解析，并贯穿召回与回执签发：

- **整名（whole）**：斜杠串是档案中的一个完整釉名（`label` 归一化后与整串相等）。请求用文字标记 `整名`/`全名`/`whole`/`exact`、上下文键 `slash_reading`/`name_reading`/`name_mode`（值 `whole`/`整名` 等）或给整串加引号标明。此读法下检索只保留整名记录，**拆开斜杠才召回的两侧釉不得进入回执**；`inspect` 的 `slash_names[].mode` 为 `whole`。
- **任选（either）**：斜杠两侧是可任选的两个名称。请求用 `任选`/`任一`/`二选一`/`either`、上下文读数 `either`/`任选` 或布尔 `alternatives: true` 标明。两侧都有通过窑温、泥体、釉面和试片时效核验的合格试片时，只要 `limit` 给足（合格条数不超过名额），在线回执的 `items` 必须完整带回两侧试片；名额不足时按排名保留每侧至少一条代表。
- **未标明（open）**：系统同时计算两种读法。若两侧读法指向同一组试片，按该组签发；若只有一种读法有合格试片，签发可行的一组；若两种读法指向不同试片，默认 **暂缓签发**，回执为 `status: manual-review`、`checks: ["ambiguous-slash-reading"]`，`details.readings` 完整列出整名与两侧各自的候选批次。档案配置 `config.slash_reading.conflict_policy` 可改为 `prefer-whole` 或 `prefer-either`，使系统按指定读法直接签批。
- 文字与上下文给出互相冲突的读法标记时，请求按 `InputError` 返回 400。

同一试烧单的幂等：相同请求重放由回执存储按请求指纹去重，重试返回同一回执、不新增签发。请求上下文带 `trial_order`（或 `order_id`/`trial_sheet`/`sheet_id`）时，回执身份以该试烧单号为准，即使重试改变 `session`/`turn`、时钟或名额，也只签发一次。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。
