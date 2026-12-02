# 开桌 Hub — 账号与桌游接入契约（Draft v0.2）

> **状态：草案，Hub P1 已完成实现；待 CABO 端 Review，未冻结。**
> 决策依据（2026-11-30 双方确认）：同父域 Cookie 共享登录态；游戏注册表入库；登出仅由 Hub 发起；注册名/展示名全局唯一。
> 范围：Hub 账号与会话、游戏注册、游戏服务端身份校验、`return_to` 导航、登出语义、新桌游接入验收。
> 不规定：各游戏内部领域模型与存储、Hub 内部表结构、邮件服务商、前端框架、具体超时数值（均标注为可配置）。
> 优先级：游戏玩法仍以 `docs/game-rules.md` 及既有游戏契约为准；本文只约定身份与接入边界，不改变任何游戏规则与裁决。

## 0. 边界原则

1. **Hub 是独立模块**：独立工程、独立部署、独立数据库；不与任何桌游共享代码、数据表或事务。游戏只通过本文定义的 HTTP 接口接入。
2. **Hub 只负责身份与目录**：账号、会话、验证码、游戏注册表。Hub 不保存房间、对局、手牌、结算等任何游戏数据，不参与游戏裁决。
3. **游戏不得自建账号体系**：注册、登录、密码、邮箱验证码、会话全部归 Hub。CABO 现有的 `/auth/*` 在接入时由 CABO 端自行移除或改为适配层，不属于 Hub 契约的一部分。
4. **接口版本化**：所有游戏可依赖的接口统一使用 `/v1/` 前缀；破坏性变更必须开新版本，不得原地修改语义。

## 1. 身份与会话概念

| 概念 | 定义 | 不得等同于 |
|---|---|---|
| Hub Account | 稳定的认证主体，标识为 `user_id`（UUID） | 游戏内 Player、展示名 |
| Display Name | 全局唯一的注册名，即各游戏展示名；大小写/首尾空白规范化后比较唯一 | 登录凭据、授权依据 |
| Hub Session | 浏览器当前有效的认证会话，由 HttpOnly Cookie `hub_session_token` 承载 | 游戏内连接、参与资格 |
| Game Player | 游戏本地玩家记录，必须通过唯一列映射 `hub_user_id` | Hub Account 本身 |
| Identity Assertion | 游戏服务端可获得的身份断言：`user_id`、`display_name`、`session_expires_at` | 邮箱、密码、Cookie 原文 |

- **邮箱只属于 Hub**，不得下发给任何游戏或出现在游戏日志中；登录只支持邮箱 + 密码。
- 游戏必须以 `user_id` 作为稳定标识；`display_name` 是可变展示信息，不得用于鉴权或唯一性判断。
- 同一 `user_id` 在不同游戏中的本地 Player 互不共享，也不得假设本地 ID 相同。

## 2. 部署与 Cookie（决策：同父域 Cookie）

1. 生产部署要求 Hub 与所有游戏位于同一可注册父域下（如 `hub.example.com`、`cabo.example.com`）。
2. 会话 Cookie：名称固定 `hub_session_token`；属性 `HttpOnly; Secure; SameSite=Lax; Path=/`；生产环境 `Domain=.example.com`（父域），开发环境为 host-only。
3. Cookie 名称与各游戏旧 Cookie（如 CABO 的 `session_token`）必须区分，接入后旧 Cookie 由游戏自行弃用。
4. 游戏前端不得读取该 Cookie（`HttpOnly`）；游戏服务端只从入站请求中取出该 Cookie 值，用于第 4 节校验。不得信任 Cookie 中存在即视为已登录。
5. 开发环境：Cookie 按主机名共享、**不区分端口**，`localhost:4321/5173/8000/8001` 可共享登录态；禁止混用 `localhost` 与 `127.0.0.1`。
6. 会话默认值（可配置）：空闲超时 30 分钟、绝对超时 7 天；`refresh` 只延长空闲期。会话令牌仅在服务端存摘要（SHA-256），不得明文落库。

## 3. Hub 浏览器接口（Hub 前端使用）

所有写接口要求 `Origin` 属于 Hub 白名单（否则 `403 UNTRUSTED_ORIGIN`）；错误响应统一为 `{ "code": string, "message": string }`。

| 方法与路径 | 请求 | 成功 | 主要错误 |
|---|---|---|---|
| `POST /v1/auth/verification-codes` | `{ email_address, purpose: "registration" }` | `202` | `429 RATE_LIMITED`、`503 EMAIL_SEND_ERROR` |
| `POST /v1/auth/register` | `{ display_name, email, password, verification_code }` | `201`（不创建会话） | `409 DISPLAY_NAME_TAKEN`、`409 EMAIL_ALREADY_REGISTERED`、`400 INVALID_VERIFICATION_CODE` |
| `POST /v1/auth/login` | `{ email, password }` | `200` + `Set-Cookie: hub_session_token`；响应 `{ user: { id, display_name } }` | `401 INVALID_CREDENTIALS`（统一文案，不区分邮箱不存在/密码错误） |
| `GET /v1/auth/me` | — | `200 { id, display_name }` | `401 SESSION_INVALID` |
| `POST /v1/auth/logout` | — | `204`，并清除 Cookie（幂等：无会话同样 `204`） | `403 UNTRUSTED_ORIGIN` |
| `POST /v1/auth/refresh` | — | `204` | `401 SESSION_INVALID` |
| `GET /v1/auth/continue?return_to=` | 查询参数 | `200 { redirect_to }`（已登录且目标合法） | `401 SESSION_INVALID`、`400 INVALID_RETURN_TARGET` |

说明：
- 注册完成**不建立会话**，前端切回登录；邮箱必须在注册前通过验证码证明控制权。
- `continue` 供账号页在渲染前判断：已登录则直接带校验后的 `redirect_to` 返回目标游戏；未登录则展示表单，登录成功后再调用一次。
- `return_to` 校验见第 6 节；任何情况下不得把会话令牌、密码、验证码放入 URL。

## 4. 游戏服务端校验接口（游戏后端 → Hub，内网）

```
POST /v1/internal/sessions/verify
Authorization: Bearer <game-service-key>
X-Hub-Session-Token: <hub_session_token 的值>

200 → { "user": { "id": "<uuid>", "display_name": "<name>" },
        "session": { "expires_at": "<RFC3339>" } }
401 → { "code": "SESSION_INVALID" | "SERVICE_UNAUTHORIZED" }
```

1. 游戏只转发 `hub_session_token` 的值（独立请求头），不得转发用户其他 Cookie。
2. 游戏可缓存校验结果，**TTL 不得超过 60 秒**；收到 `401` 必须立即视为未登录。`expires_at` 是校验时刻的空闲到期时间，游戏不得据此续期。
3. 该接口为服务间调用，不向浏览器暴露；`game-service-key` 由 Hub 按游戏签发，仅存摘要，支持轮换（新旧密钥短期并存后吊销旧密钥；过渡期默认 24 小时，可配置）。
4. 游戏不得通过任何方式自行续期或恢复已失效的 Hub 会话；**校验调用本身不会延长会话**，只有 Hub 浏览器的 `me`/`refresh`/`continue` 会触碰空闲期。

## 5. 游戏注册表（决策：入库）

Hub 数据库维护游戏注册信息（字段为实现细节，契约要求以下信息必须存在）：

- 标识：`slug`（唯一，如 `cabo`）、标题。
- 展示：简介、玩法标签、人数/时长/难度文案、封面地址、`status`（`live` / `soon` / `hidden`）、排序。
- 导航：`launch_url`（进入游戏入口）、`rules_url`（可选）。
- 信任边界：`allowed_return_origins`（允许 `return_to` 的精确 Origin 列表）。
- 接入凭据：服务密钥（签发一次、摘要存储、可轮换）。

规则：
1. 注册/变更通过 Hub 管理命令或运维脚本完成，MVP 不提供公开自助注册接口。
2. **新增桌游不需要修改 Hub 代码**：入库 + 游戏端适配即可上线（验收见第 11 节）。
3. 公开目录：`GET /v1/games` 返回 `live`/`soon` 游戏的展示字段（不含服务密钥、不做个人化）。Hub 前端以该接口为最终唯一目录来源；P1 暂保留 `hub/src/games.js` 静态目录，按 P3 迁移。
4. Hub 不向游戏推送目录或账号变更；游戏不得读取 Hub 数据库。

## 6. 入口、返回与 `return_to`

1. 游戏发现用户未登录时，跳转到 Hub 账号页：
   `https://hub.<domain>/auth.html?return_to=<urlencode(游戏内绝对地址)>`
2. Hub 校验 `return_to`：必须是绝对 URL，且其 `scheme://host:port` 精确匹配该游戏注册的 `allowed_return_origins`；校验失败返回 `INVALID_RETURN_TARGET`，前端回落到大厅，绝不跳转到未注册地址（防开放重定向）。
3. 登录/已登录后由 `continue` 返回 `redirect_to`，浏览器跳回游戏；跳转 URL 中不得携带任何会话凭据。
4. 进入游戏：Hub 大厅从目录读取 `launch_url`，直接跳转即可（同父域 Cookie 自动携带）。
5. 返回大厅：每个游戏页面必须提供「返回大厅」入口（Hub 根地址）；游戏内的房间号深链由游戏自行定义，Hub MVP 不调用游戏接口。

## 7. 登出与会话终止（决策：仅 Hub 发起）

1. 登出唯一入口是 Hub 的 `POST /v1/auth/logout`（账号菜单）。
2. 游戏**不得**提供自己的"退出登录"接口或按钮，不得自行删除/改写 Hub Cookie；游戏只提供「返回大厅」。
3. 会话终止后的传播：Hub 撤销后，游戏最迟在 60 秒内（缓存 TTL 到期）拒绝旧会话；收到 `401` 立即清除本地身份并跳转 Hub 登录。
4. 长时间连接（WebSocket）：游戏必须在连接建立时完成一次校验；会话在连接期间过期的处置属于游戏自身策略，但不得延长 Hub 会话有效期。
5. 用户清理浏览器 Cookie、会话空闲/绝对超时，均视为登出，游戏行为同上。

## 8. 昵称与账号规则（决策：全局唯一维持）

1. `display_name` 在 Hub 全局唯一（规范化后忽略大小写与首尾空白），注册时校验；未来若开放改名，新名字仍须全局唯一并即时影响各游戏的展示。
2. 游戏不得允许用户在游戏内改注册名/展示名；游戏内显示名一律取 Hub 下发的 `display_name`（可变展示信息）。
3. 注册与登录规则以 Hub 为准：邮箱验证码注册、邮箱 + 密码登录、注册不建立会话。游戏不得另设注册名或密码。

## 9. 安全要求

- Hub 所有写接口校验 `Origin` 白名单；Cookie `HttpOnly + Secure + SameSite=Lax`。
- 验证码：只存摘要、一次有效、有有效期与尝试上限，发送与登录均有频率限制。
- 登录失败统一文案，不得据此暴露账号是否存在；注册冲突允许明确提示（产品取舍，沿用现有 CABO 体验）。
- 游戏服务端不得记录 Cookie、服务密钥、邮箱；日志中只允许出现 `user_id`。
- 内部校验接口不暴露公网（内网调用或 mTLS）；服务密钥泄露可单独轮换，不影响其他游戏。
- Hub 不接收、不存储任何游戏状态；游戏不向 Hub 上传对局数据。

## 10. 错误码约定

| code | 场景 |
|---|---|
| `INVALID_CREDENTIALS` | 登录失败（统一） |
| `SESSION_INVALID` | 会话缺失/过期/已撤销 |
| `SERVICE_UNAUTHORIZED` | 游戏服务密钥无效 |
| `DISPLAY_NAME_TAKEN` / `EMAIL_ALREADY_REGISTERED` | 注册冲突 |
| `INVALID_VERIFICATION_CODE` | 验证码错误/过期/已消费 |
| `EMAIL_SEND_ERROR` | 验证码邮件发送失败（`503`） |
| `RATE_LIMITED` | 频率限制 |
| `INVALID_RETURN_TARGET` | `return_to` 不在注册白名单 |
| `UNTRUSTED_ORIGIN` | 写接口 `Origin` 不在白名单（`403`） |
| `INVALID_REQUEST` | 请求体格式或字段校验失败（`400`） |

## 11. 新桌游接入验收清单

每款游戏接入必须通过以下检查：

1. 无会话请求：业务接口 401，页面跳转 Hub 登录并携带合法 `return_to`。
2. 有会话请求：校验通过，`user_id` 多次校验稳定，`display_name` 与 Hub 一致。
3. 首次登录：本地 Player 按 `hub_user_id` 唯一映射，并发首登只产生一条记录。
4. 登出/过期：Hub 登出后 ≤60 秒内游戏拒绝旧会话；WebSocket 新连接被拒绝。
5. 越权跳转：未注册 Origin 的 `return_to` 被拒绝，浏览器停留在 Hub，不外跳。
6. 账号面：游戏不存在注册/登录/找回密码/验证码接口与界面。
7. 凭据面：游戏存储中无 Hub 会话令牌、无邮箱、无密码；日志抽检通过。
8. 导航面：游戏页有「返回大厅」；Hub 目录 `launch_url` 可直达游戏。

## 12. 实施阶段

- **P1**：Hub 后端实现第 3、4 节与注册表；Hub 前端从 Mock 切换到真实接口（`hub/src/mock-auth.js` 一层替换），账号页支持 `return_to`。
- **P2**：CABO 端适配：接入校验中间件与 `hub_user_id` 映射，移除旧 `/auth/*` 与游戏内登录页，补「返回大厅」；联调登出、重连、WebSocket。
- **P3**：第二款游戏（宝石商人）按第 11 节接入，验证"零 Hub 代码改动"；Hub 前端目录切到 `GET /v1/games`。
- **P4（可选）**：若游戏迁出父域或需第三方接入，Hub 演进为 OIDC 提供方；第 4 节接口可作为过渡期兼容层保留。

### 12.1 P1 实现状态（2026-11-30）

- `hub/backend`：FastAPI + SQLAlchemy，独立工程与数据库；开发默认 SQLite，`HUB_DATABASE_URL` 可切换 PostgreSQL；启动时自动建表（生产应改用迁移）。
- 已实现第 3、4 节全部接口与 `GET /v1/games`；管理命令：`python -m app.cli register-game|rotate-service-key|list-games|seed-dev`。
- 开发邮件发送器为控制台输出；生产发信服务商仍见第 13 节开放项。
- Hub 前端账号页与大厅账户区已切换到真实接口；`?mock=1` 保留离线演示。目录仍使用静态 `games.js`，按 P3 迁移。

## 13. 待确认 / 开放项

- 会话空闲/绝对超时的最终数值（当前建议 30 分钟 / 7 天）。
- 邮件服务商与发信域名；验证码位数与有效期。
- `logo`/封面版权信息的目录字段是否需要入库。
- 改昵称、头像、账号注销是否进入 Hub 范围（当前不在 MVP）。
- 游戏目录接口的缓存策略（公开、可短缓存）。
- `allowed_return_origins` 是否需要支持路径前缀（当前仅精确 Origin）。

## 14. 变更记录

| 版本 | 日期 | 说明 |
|---|---|---|
| v0.1 | 2026-11-30 | 草案：同父域 Cookie、注册表入库、Hub 独有登出、全局唯一昵称 |
| v0.2 | 2026-11-30 | P1 实现对齐：错误响应 `{code,message}`、幂等登出、内部校验不续期、密钥轮换过渡期、补充错误码与实现状态 |
