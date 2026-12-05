# 太仓华润燃气（Home Assistant）

太仓华润燃气集成，基于华润燃气**微网厅 H5 接口**（`mbhapp.crcgas.com`），一次抓包配置后靠 `doRefreshToken` 自动续期，无需反复抓包。

## 为什么不用旧集成

旧的 `ha-crcgas` 走微信小程序接口（`wmp-svc.crcgas.com`），令牌刷新依赖短期 `wxCode`，且微信小程序的 `accountId` 与集成争抢单一会话——登录一次小程序就会把集成踢下线。

本集成改用微网厅 H5 接口：`doRefreshToken` 只需 `bo-token` + `refresh-token` 两个头，不依赖 `wxCode`，可以无限滑动续期。数据接口也更全（余额、月账单、用气图表、阶梯明细、缴费历史）。

> 注意：华润服务端按账户维护单一会话。若你在手机上登录华润燃气小程序/微网厅，仍可能挤掉集成令牌。要长期稳定，配置后请不要再用微信登录燃气小程序。

## 令牌机制

| 令牌 | 寿命 | 说明 |
|---|---|---|
| `bo-token` | 30 分钟 | 业务请求令牌 |
| `refresh-token` | 45 分钟，**一次性** | 刷新后旧令牌立即失效 |

集成每 **20 分钟**自动刷新一次（< 30 分钟寿命，留足余量），刷新成功后把**新旧两对令牌都写回配置**。刷新失败后 2 分钟快速重试，连续失败才判定失效。

## 安装

### Marketplace（原 HACS）
1. Marketplace → 集成 → 自定义仓库，添加 `https://github.com/cxyttboy/ha-taicang-gas`
2. 搜索「太仓华润燃气」并安装，重启 HA
3. 设置 → 设备与服务 → 添加集成 → 搜索「太仓华润燃气」

### 手动
把 `custom_components/taicang_gas` 复制到 HA 配置目录的 `custom_components/` 下，重启 HA。

## 首次抓包（只需一次）

用 WMPFDebugger 抓华润燃气微网厅（公众号 H5，域名 `mbhapp.crcgas.com`）的 `getLoginInfo` 请求，从响应 `dataResult` 里取三个值：

- `consNo`（户号，也在 `queryConsumerList` 响应里）
- `bo-token`
- `refresh-token`

> 微信 code 和令牌都是一次性的。抓到后请尽快配置（45 分钟内），否则 `refresh-token` 过期需重抓。配置提交时集成会自动验证并刷新一次，换取新鲜令牌。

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

- **集成状态 = 密钥过期**：令牌被挤下线或长期未刷新。重新抓一次包，在集成选项里无法改令牌，需删除后重新添加集成。
- **余额正常但图表空**：检查 `monthlist` 属性是否有数据；燃气账单是月粒度，接口无日明细，`daylist` 为空属正常。
- **令牌剩余分钟数**：在聚合实体属性 `token_remaining_minutes` 查看，不泄露令牌内容。

## 版本

- 1.0.0：首个版本，基于微网厅接口，一次抓包 + 自动续期，精简 15 个实体。
