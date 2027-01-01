# 太仓华润燃气（Home Assistant）

太仓华润燃气集成，基于华润燃气**微网厅 H5 接口**（`mbhapp.crcgas.com`）。抓包获取令牌后可正常使用约 55 分钟；到期后用 Reqable 重抓一次并在集成「重新配置」中填入新令牌，提交即生效。

## 为什么不用旧集成

旧的 `ha-crcgas` 走微信小程序接口（`wmp-svc.crcgas.com`），令牌刷新依赖短期 `wxCode`，且微信小程序的 `accountId` 与集成争抢单一会话——登录一次小程序就会把集成踢下线。

本集成改用微网厅 H5 接口，业务请求只需 `bo-token` + `consNo` 两个头，不依赖 `wxCode`，数据接口也更全（余额、月账单、用气图表、阶梯明细、缴费历史）。

> 注意：华润服务端按账户维护单一会话。若你在手机上登录华润燃气小程序/微网厅，仍可能挤掉集成令牌。

## 令牌机制（实测结论）

分析微网厅 H5 前端 `index.*.js` 与完整抓包后确认：

- 前端**不调用** `/public/doRefreshToken`（该接口属于小程序渠道，用 H5 令牌调用会返回 `token不合法或已过期`）。
- 前端每 60 秒检查一次，登录超过 **55 分钟**（`xt = 33e5` ms）后重新跳转微信 OAuth 授权获取新 `code`，再调 `getLoginInfo` 换一对新令牌。
- `refresh-token` 由 `getLoginInfo` 一并返回并保存在前端状态里，但 H5 业务请求头**不使用**它。

| 令牌 | JWT 实测寿命 | 说明 |
|---|---|---|
| `bo-token` | 60 分钟（exp - created = 3600s） | 业务请求令牌，前端 55 分钟强制重授权 |
| `refresh-token` | 90 分钟（exp - created = 5400s） | 由 `getLoginInfo` 返回，H5 渠道不用于续期 |

集成每 **20 分钟**做一次令牌探活：先尝试 `doRefreshToken`（兼容小程序渠道），不可用时以业务接口 `queryConsumerList` 探活当前 `bo-token`。令牌确实过期时把集成状态置为「密钥过期」，等待重新抓包；不会再把有效令牌误判为 `invalid_token`。

## 安装

### Marketplace（原 HACS）
1. Marketplace → 集成 → 自定义仓库，添加 `https://github.com/cxyttboy/ha-taicang-gas`
2. 搜索「太仓华润燃气」并安装，重启 HA
3. 设置 → 设备与服务 → 添加集成 → 搜索「太仓华润燃气」

### 手动
把 `custom_components/taicang_gas` 复制到 HA 配置目录的 `custom_components/` 下，重启 HA。

## 抓包获取令牌

用 **Reqable** 抓华润燃气微网厅 H5（域名 `mbhapp.crcgas.com`）的 `getLoginInfo` 请求，从**响应 `dataResult`** 里取三个值：

- `consNo`（户号，也在 `queryConsumerList` 响应里）
- `bo-token`
- `refresh-token`

> `code` 一次性，不可重放这条请求；抓到后尽快填入配置（约 55 分钟内有效）。提交时集成会用业务接口验证，并把令牌写入配置选项，触发重载立即生效。令牌到期后重复此步，在「重新配置」填入新 `bo-token` 和 `refresh-token` 即可，无需删除集成。

## 配置

| 配置项 | 说明 | 默认 |
|---|---|---|
| `cons_no` | 燃气户号 | 必填 |
| `bo_token` | 抓包得到的 bo-token | 必填 |
| `refresh_token` | 抓包得到的 refresh-token | 必填 |
| `scan_interval` | 业务数据刷新间隔（分钟） | 30 |
| `tier1_max` | 一档年度上限（m³） | 400 |
| `tier1_price` | 一档气价（元/m³） | 2.99 |
| `tier2_max` | 三档起始量（m³，一档+二档） | 1000 |
| `tier2_price` | 二档气价（元/m³） | 3.59 |
| `tier3_price` | 三档气价（元/m³） | 4.49 |
| `billing_cycle` | 阶梯计费周期 | 1.1-12.31 |

## 实体

精简输出，共 15 个：

- **燃气辅助信息**（聚合实体）：`state` = 余额，`attributes` 含 `date` / `monthlist` / `yearlist` / `jiaofei` / `paylist` / `计费标准` / `step_usage` / `year_total` / `token_remaining_minutes` 等，直接喂给 `electricity-info-card`
- 8 个标量：账户余额、欠费金额、本期表读数、本期用气量、账单金额、最近缴费时间、最近缴费金额、集成状态
- 6 个阶梯：一/二/三档价格、一/二档上限、计费周期

## 卡片配置

```yaml
type: custom:electricity-info-card
theme: light
name: 太仓华润燃气
multiclass:
  "user1":
    utility_type: gas
    info: 太仓华润燃气
    entity: sensor.taicang_gas_燃气辅助信息
    jiaofei_entity: >-
      sensor.taicang_gas_燃气辅助信息,[node:jiaofei,date:date,pay_amount:pay_amount,pay_mode:pay_mode]
    hide: time-distribution-bar,pie-chart-section
```

`entity` 请替换为 HA 实际分配的实体 ID（开发者工具 → 状态里搜「燃气辅助信息」）。不要在卡片里写 `tier1_max` / `tier1_price` 等手动阶梯参数，阶梯额度与价格统一在集成中配置。

## 排错

- **集成状态 = 密钥过期 / 配置报 `invalid_token`**：令牌已到期或被挤下线。用 Reqable 重抓微网厅 H5 `getLoginInfo` 响应，在集成「重新配置」中同时填入新 `bo-token` 和 `refresh-token`，提交后自动重载生效。
- **余额正常但图表空**：检查 `monthlist` 属性是否有数据；燃气账单是月粒度，接口无日明细，`daylist` 为空属正常。
- **令牌剩余分钟数**：在聚合实体属性 `token_remaining_minutes` 查看，不泄露令牌内容。
- 若希望到期时收到提醒，可配合「燃气掉线自愈」自动化：检测到集成状态异常或长时间未更新时推送手机/站内通知，提示重新抓包。

## 版本

- 1.0.0：首个版本，基于微网厅接口，精简 15 个实体。
- 1.1.0：修正令牌机制（H5 不支持 doRefreshToken 自动续期）；配置/选项验证改为业务接口探活，提交新令牌立即重载生效；修复 `OptionsFlow.config_entry` 只读属性导致的 500。
