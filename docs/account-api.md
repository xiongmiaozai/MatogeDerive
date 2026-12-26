# 账号接口契约（软件 ↔ 材质领航）

`MatogeDerive` 的账号不是软件自己发的一套，而是**用 texnavi 的账号**。
软件只保存站点签发的 token，不保存密码；「放行权」在站点侧。

现状：`texnavi.com` 目前是 CloudBase 托管的前端应用，`/api/*` 全部落到前端路由
（返回 HTML），没有可用的账号 REST 接口。所以软件现在的行为是：
默认地址 `https://texnavi.com`，接口不存在 → 提示「站点还没开通账号接口」，
保持游客态，本地功能完全不受影响。站点把下面几个云函数挂上去，软件不用改一行。

## 通用约定

- 全部 `POST`（除了 `me` 用 `GET`），请求/响应都是 `application/json`
- 成功：HTTP 200 + JSON 对象
- 失败：HTTP 4xx/5xx + `{"message": "人话错误"}`，软件会把它显示给用户
- 鉴权头：`Authorization: Bearer <access_token>`
- 路径前缀固定 `/api/auth`（软件里写死，见 `account_api.py`）

## 1. 申请设备码

`POST /api/auth/device/code`，body `{}`

```json
{
  "device_code": "长随机串（软件用它轮询，别外露）",
  "user_code": "4-8 位人类可读码，如 K7M3QD",
  "verify_url": "https://texnavi.com/device",
  "interval": 3,
  "expires_in": 300
}
```

站点侧要落一条待授权记录：`{device_code, user_code, status: pending, expires_at}`。

## 2. 轮询授权结果

`POST /api/auth/device/token`，body `{"device_code": "..."}`

| 情况 | 响应 |
|---|---|
| 用户还没确认 | `200 {"pending": true}` |
| 用户在网站点了「允许」 | `200 {"access_token": "...", "user": {...}}` |
| 码过期 / 被拒 | `400 {"message": "授权已过期"}` |

`user` 结构（软件只用到 name / slug / email / id）：

```json
{"id": "u_123", "name": "我马上就睡觉觉", "slug": "matoge",
 "email": "a@b.com", "avatar": "https://…"}
```

## 3. 邮箱密码登录（可选，但软件界面已经留了入口）

`POST /api/auth/login`，body `{"email": "...", "password": "..."}`

- 成功：`200 {"access_token": "...", "user": {...}}`
- 账号或密码错：`401 {"message": "邮箱或密码不正确"}`

软件**不保存密码**，只用这一次。

## 4. 取当前用户

`GET /api/auth/me`，头 `Authorization: Bearer …`

```json
{"user": {"id": "u_123", "name": "...", "slug": "...", "email": "..."}}
```

token 失效返回 `401`，软件会提示「登录已失效，请重新登录」。

## 5. 退出

`POST /api/auth/logout`，头 `Authorization: Bearer …`

返回什么都行；站点没实现也不会拦住用户退出（软件本地档案照样清）。

## 网站上的确认页（`verify_url`）

建议做成这样，正好对上「网站能检测到软件账号、自己决定放不放行」：

```
设备授权
  [ K7M3QD ]
  有软件正在请求使用你的账号登录
  应用：MatogeDerive · 1024x 母包派生工具
  位置：Windows · 首次请求 14:22
  [ 允许 ]  [ 拒绝 ]
```

用户点「允许」→ 把该 `device_code` 的记录置为 `approved` 并绑定当前用户；
点「拒绝」→ 置为 `denied`。轮询接口据此返回。

## 软件侧对应文件

| 文件 | 作用 |
|---|---|
| `account_api.py` | 上面 5 个接口的客户端；把失败分成 offline / unavailable / unauthorized / error 四类 |
| `account_store.py` | 本机档案 `account.json`：token + 昵称，无密码，删文件即退出 |
| `account_dialog.py` | 账号窗口：游客 / 设备码等待 / 已登录三页；顶栏身份回填 |
| 设置 → 通用 → 账号服务 | 换站点地址（默认 `https://texnavi.com`，留空用默认） |

## 联调自查

站点接口上线后，在本机跑：

```powershell
python -c "import account_api as a; print(a.device_code('https://texnavi.com'))"
```

拿到 6 位码说明通了；报 `unavailable` 说明路由还没挂上。
