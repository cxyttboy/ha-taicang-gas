"""太仓华润燃气集成常量。

数据来自华润燃气微网厅 H5 接口 mbhapp.crcgas.com/bizonline，
不依赖微信小程序 wxCode，靠 doRefreshToken 滑动续期。
"""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "taicang_gas"
PLATFORM_NAME = "太仓华润燃气"
PLATFORMS = [Platform.SENSOR]

# 微网厅 H5 接口（与旧集成的 wmp-svc.crcgas.com 小程序接口是两套体系）
BASE_URL = "https://mbhapp.crcgas.com/bizonline"
API_REFRESH_TOKEN = "/public/doRefreshToken"
API_QUERY_ARREARS = "/pay/queryArrears"
API_QUERY_CONSUMER = "/consumer/queryConsumerList"
API_GET_BILL_LIST = "/gasbill/getGasBillList"
API_GET_BILL_DETAIL = "/gasbill/getBillDetail"
API_GET_CHART = "/gasbill/getGasBillList4Chart"
API_QUERY_PAY_HISTORY = "/pay/queryPayHistory"
API_GET_METER_INFO = "/reportnum/getMeterInfo"
API_GET_BIZ_BILL = "/bizbill/getBizBill"

# 配置键
CONF_CONS_NO = "cons_no"
CONF_BO_TOKEN = "bo_token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_TIER1_MAX = "tier1_max"
CONF_TIER1_PRICE = "tier1_price"
CONF_TIER2_MAX = "tier2_max"
CONF_TIER2_PRICE = "tier2_price"
CONF_TIER3_PRICE = "tier3_price"
CONF_BILLING_CYCLE = "billing_cycle"

# 阶梯默认值（与旧 gas_aux_info 当前 HA 生效值一致）
DEFAULT_TIER1_MAX = 400.0
DEFAULT_TIER1_PRICE = 2.99
DEFAULT_TIER2_MAX = 1000.0
DEFAULT_TIER2_PRICE = 3.59
DEFAULT_TIER3_PRICE = 4.49
DEFAULT_BILLING_CYCLE = "1.1-12.31"
GAS_USAGE_UNIT = "m³"
GAS_PRICE_UNIT = "元/m³"

# 令牌：bo-token 30 分钟、refresh-token 45 分钟；20 分钟刷新留足余量
TOKEN_REFRESH_INTERVAL = timedelta(minutes=20)
TOKEN_RETRY_INTERVAL = timedelta(minutes=2)
TOKEN_REFRESH_RETRIES = 2
DEFAULT_SCAN_INTERVAL = 30  # 分钟，业务数据刷新

# 集成状态
INTEGRATION_STATUS = {
    "normal": "正常",
    "token_expired": "密钥过期",
    "network_error": "网络异常",
    "refreshing": "令牌刷新中",
}

# 精简版标量传感器（卡片不读取，供设备页/自动化使用）
SCALAR_SENSORS = {
    "account_balance": ("燃气账户余额", "¥", "mdi:wallet", "monetary", "measurement"),
    "arrears": ("欠费金额", "¥", "mdi:cash", "monetary", "measurement"),
    "this_read": ("本期表读数", "m³", "mdi:gauge", "gas", "total_increasing"),
    "this_gas_used": ("本期用气量", "m³", "mdi:fire", "gas", "total_increasing"),
    "bill_amount": ("账单金额", "¥", "mdi:receipt", "monetary", "measurement"),
    "last_pay_time": ("最近缴费时间", None, "mdi:clock-outline", None, None),
    "last_pay_amount": ("最近缴费金额", "¥", "mdi:cash-multiple", "monetary", "measurement"),
    "integration_status": ("集成状态", None, "mdi:checkbox-marked-circle", None, None),
}

# 阶梯额度/价格传感器
TIER_SENSORS = {
    "tier1_price": ("一阶梯价格", GAS_PRICE_UNIT, "mdi:currency-cny"),
    "tier1_max": ("一阶梯上限", GAS_USAGE_UNIT, "mdi:numeric-1-circle-outline"),
    "tier2_price": ("二阶梯价格", GAS_PRICE_UNIT, "mdi:currency-cny"),
    "tier2_max": ("二阶梯上限", GAS_USAGE_UNIT, "mdi:numeric-2-circle-outline"),
    "tier3_price": ("三阶梯价格", GAS_PRICE_UNIT, "mdi:currency-cny"),
    "billing_cycle": ("阶梯计费周期", None, "mdi:calendar-range"),
}
