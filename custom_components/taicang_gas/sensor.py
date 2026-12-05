"""太仓华润燃气传感器。

精简版输出：
  1. 聚合实体（燃气辅助信息）：state=余额，attributes 符合 electricity-info-card v4 契约
  2. 8 个关键标量传感器（余额/欠费/读数/用量/账单/缴费/状态）
  3. 6 个阶梯额度/价格传感器

所有数据直接来自微网厅 API，不再桥接旧集成的历史文件。
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Optional

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import TaicangGasApi, TokenExpiredError
from .const import (
    CONF_BILLING_CYCLE,
    CONF_SCAN_INTERVAL,
    CONF_TIER1_MAX,
    CONF_TIER1_PRICE,
    CONF_TIER2_MAX,
    CONF_TIER2_PRICE,
    CONF_TIER3_PRICE,
    DEFAULT_BILLING_CYCLE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIER1_MAX,
    DEFAULT_TIER1_PRICE,
    DEFAULT_TIER2_MAX,
    DEFAULT_TIER2_PRICE,
    DEFAULT_TIER3_PRICE,
    DOMAIN,
    GAS_PRICE_UNIT,
    GAS_USAGE_UNIT,
    INTEGRATION_STATUS,
    SCALAR_SENSORS,
    TIER_SENSORS,
)

_LOGGER = logging.getLogger(__name__)


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "" or value in ("unknown", "unavailable"):
        return None
    try:
        return float(str(value).replace(",", "").replace("¥", "").strip())
    except (TypeError, ValueError):
        return None


def _norm_month(value: Any) -> Optional[str]:
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})", s)
    if not m:
        m = re.fullmatch(r"(20\d{2})(\d{2})", s)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None


def _num(value: Any, default: float = 0.0) -> float:
    v = _to_float(value)
    return default if v is None else v


class TaicangGasCoordinator(DataUpdateCoordinator):
    """协调器：定时拉取微网厅数据，令牌失效时保留上次成功数据。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: TaicangGasApi):
        minutes = entry.options.get(CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        try:
            interval = timedelta(minutes=max(1, int(minutes)))
        except (TypeError, ValueError):
            interval = timedelta(minutes=DEFAULT_SCAN_INTERVAL)
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=interval)
        self.entry = entry
        self.api = api

    def _tier(self) -> dict:
        d = self.entry.options
        data = self.entry.data
        pick = lambda key, default: d.get(key, data.get(key, default))
        t1_max = _num(pick(CONF_TIER1_MAX, DEFAULT_TIER1_MAX), DEFAULT_TIER1_MAX)
        t2_max = _num(pick(CONF_TIER2_MAX, DEFAULT_TIER2_MAX), DEFAULT_TIER2_MAX)
        return {
            "tier1_max": t1_max,
            "tier1_price": _num(pick(CONF_TIER1_PRICE, DEFAULT_TIER1_PRICE), DEFAULT_TIER1_PRICE),
            "tier2_max": t2_max,
            "tier2_price": _num(pick(CONF_TIER2_PRICE, DEFAULT_TIER2_PRICE), DEFAULT_TIER2_PRICE),
            "tier3_price": _num(pick(CONF_TIER3_PRICE, DEFAULT_TIER3_PRICE), DEFAULT_TIER3_PRICE),
            "billing_cycle": pick(CONF_BILLING_CYCLE, DEFAULT_BILLING_CYCLE) or DEFAULT_BILLING_CYCLE,
            "usage_unit": GAS_USAGE_UNIT,
            "price_unit": GAS_PRICE_UNIT,
        }

    async def _async_update_data(self) -> dict:
        api = self.api
        errors = 0
        result: dict = {
            "account_balance": None, "arrears": 0.0, "this_read": None,
            "this_gas_used": 0.0, "bill_amount": 0.0, "last_pay_time": "未知",
            "last_pay_amount": 0.0,
        }

        # 1. 余额/欠费/抄表日
        try:
            ar = await api.async_query_arrears()
            result["account_balance"] = _to_float(ar.get("totalGasBalance"))
            result["arrears"] = _num(ar.get("totalGasAmount"))
            result["last_mr_date"] = ar.get("lastMrDate", "未知")
        except Exception as e:
            errors += 1
            _LOGGER.debug("查询余额失败: %s", e)

        # 2. 账单列表 -> monthlist / yearlist / 本期账单
        bills = []
        try:
            bills = await api.async_get_bill_list(page=1, page_num=24)
        except Exception as e:
            errors += 1
            _LOGGER.debug("查询账单失败: %s", e)

        monthlist = []
        for b in bills:
            mk = _norm_month(b.get("billYm"))
            if not mk:
                continue
            usage = _num(b.get("gasAmt"))
            amount = _num(b.get("billAmt"))
            monthlist.append({
                "month": mk, "day": mk, "date": mk,
                "usage": round(usage, 2), "amount": round(amount, 2),
                "monthEleNum": round(usage, 2), "monthEleCost": round(amount, 2),
                "monthTPq": 0, "monthPPq": 0, "monthNPq": round(usage, 2), "monthVPq": 0,
            })
        monthlist.sort(key=lambda x: x["month"])

        year_map: dict = {}
        for item in monthlist:
            y = item["month"][:4]
            agg = year_map.setdefault(y, {
                "year": y, "day": y, "date": y, "usage": 0.0, "amount": 0.0,
                "yearEleNum": 0.0, "yearEleCost": 0.0,
                "yearTPq": 0, "yearPPq": 0, "yearNPq": 0.0, "yearVPq": 0,
            })
            for k in ("usage", "amount", "yearEleNum", "yearEleCost", "yearNPq"):
                agg[k] += item["usage" if k in ("usage", "yearEleNum", "yearNPq") else "amount"]
        yearlist = []
        for y in sorted(year_map, reverse=True):
            agg = year_map[y]
            for k in ("usage", "amount", "yearEleNum", "yearEleCost", "yearNPq"):
                agg[k] = round(agg[k], 2)
            yearlist.append(agg)

        # 3. 账单详情 -> 本期读数/用气/阶梯
        step_used = {}
        if bills:
            latest = bills[0]
            result["bill_amount"] = _num(latest.get("billAmt"))
            try:
                detail = await api.async_get_bill_detail(
                    str(latest.get("billYm", "")), str(latest.get("applicationNo", ""))
                )
                if detail:
                    result["this_read"] = _to_float(detail.get("thisRead"))
                    result["this_gas_used"] = _num(detail.get("gasUsed"))
                    for step in detail.get("gasStepList", []) or []:
                        stype = str(step.get("stepType", ""))
                        if "一阶" in stype:
                            step_used["step1"] = _num(step.get("gasUsed"))
                        elif "二阶" in stype:
                            step_used["step2"] = _num(step.get("gasUsed"))
                        elif "三阶" in stype:
                            step_used["step3"] = _num(step.get("gasUsed"))
            except Exception as e:
                errors += 1
                _LOGGER.debug("查询账单详情失败: %s", e)

        # 4. 缴费历史 -> jiaofei / paylist
        try:
            pays = await api.async_query_pay_history(page=1, page_num=50)
        except Exception as e:
            errors += 1
            pays = []
            _LOGGER.debug("查询缴费历史失败: %s", e)

        jiaofei = []
        paylist = []
        for p in pays:
            dt = str(p.get("payTime", ""))[:19]
            amount = _to_float(p.get("payAmount"))
            method = str(p.get("payType", ""))
            jiaofei.append({"date": dt, "pay_amount": amount, "pay_mode": method})
            paylist.append({
                "payDate": dt,
                "rcvAmt": str(amount) if amount is not None else "",
                "payModeName": method,
            })
            if result["last_pay_time"] == "未知":
                result["last_pay_time"] = dt
                result["last_pay_amount"] = amount or 0.0

        # 5. 年度用气图表 -> 本年累计（阶梯角标用）
        year_total = 0.0
        try:
            chart = await api.async_get_chart()
            this_gas = chart.get("thisGas") or []
            year_total = round(sum(_num(g) for g in this_gas if g is not None), 2)
        except Exception as e:
            _LOGGER.debug("查询用气图表失败: %s", e)

        # 计费标准（卡片 v4 直接读取）
        tier = self._tier()
        year = datetime.now().year
        standard = {
            "计费标准": "年阶梯",
            "年阶梯第2档起始用气量": tier["tier1_max"],
            "年阶梯第3档起始用气量": tier["tier2_max"],
            "年阶梯第1档气价": tier["tier1_price"],
            "年阶梯第2档气价": tier["tier2_price"],
            "年阶梯第3档气价": tier["tier3_price"],
            "当前年阶梯起始日期": f"{year}.01.01",
            "当前年阶梯结束日期": f"{year}.12.31",
            "计费周期": tier["billing_cycle"],
            "用量单位": GAS_USAGE_UNIT,
            "单价单位": GAS_PRICE_UNIT,
        }

        balance = result["account_balance"]
        # 剩余天数：按当年日均燃气费估算
        current_year = datetime.now().year
        year_amount = next((i["amount"] for i in yearlist if i["year"] == str(current_year)), 0.0)
        elapsed = max(1, (datetime.now() - datetime(current_year, 1, 1)).days + 1)
        avg_daily = year_amount / elapsed if year_amount else 0.0
        remaining_days = int(balance // avg_daily) if balance and balance > 0 and avg_daily > 0 else 0

        # 状态判定：令牌失效优先
        token_dead = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id, {}).get("token_dead", False)
        if token_dead:
            status = "token_expired"
        elif errors >= 3:
            status = "network_error"
        else:
            status = "normal"

        result.update({
            "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "daylist": [],  # 燃气账单月粒度，接口无日明细
            "monthlist": monthlist,
            "yearlist": yearlist,
            "jiaofei": jiaofei,
            "paylist": paylist,
            "bill_count": len(monthlist),
            "剩余天数": remaining_days,
            "计费标准": standard,
            "tier": tier,
            "step_used": step_used,
            "year_total": year_total,
            "integration_status": status,
            "token_remaining_minutes": api.token_remaining_minutes(),
            "refresh_remaining_minutes": api.refresh_token_remaining_minutes(),
        })

        # stale-while-error：全部接口失败但已有旧数据时保留旧值
        if errors >= 4 and self.data:
            stale = dict(self.data)
            stale["integration_status"] = status
            stale["date"] = result["date"]
            stale["_stale"] = True
            return stale

        if status == "token_expired" and self.data:
            stale = dict(self.data)
            stale["integration_status"] = "token_expired"
            stale["date"] = result["date"]
            return stale

        return result


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    api = hass.data[DOMAIN][entry.entry_id]["api"]
    coordinator = TaicangGasCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id]["coordinator"] = coordinator

    entities = [TaicangGasAuxSensor(coordinator, entry)]
    entities += [
        TaicangGasScalarSensor(coordinator, entry, key, cfg)
        for key, cfg in SCALAR_SENSORS.items()
    ]
    entities += [
        TaicangGasTierSensor(coordinator, entry, key, cfg)
        for key, cfg in TIER_SENSORS.items()
    ]
    async_add_entities(entities)


class _Base(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._entry = entry

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name="太仓华润燃气",
            manufacturer="太仓华润燃气",
            model="微网厅 H5 接口",
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return super().available


class TaicangGasAuxSensor(_Base):
    """聚合实体：直接喂给 electricity-info-card。"""

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{DOMAIN}_aux_{entry.entry_id}"
        self._attr_name = "燃气辅助信息"
        self._attr_icon = "mdi:fire"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_native_unit_of_measurement = "CNY"

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get("account_balance")

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        return {
            "date": data.get("date"),
            "剩余天数": data.get("剩余天数", 0),
            "daylist": data.get("daylist", []),
            "monthlist": data.get("monthlist", []),
            "yearlist": data.get("yearlist", []),
            "jiaofei": data.get("jiaofei", []),
            "paylist": data.get("paylist", []),
            "bill_count": data.get("bill_count", 0),
            "计费标准": data.get("计费标准"),
            "tier_config": data.get("tier"),
            "step_usage": data.get("step_used", {}),
            "year_total": data.get("year_total", 0),
            "usage_unit": GAS_USAGE_UNIT,
            "price_unit": GAS_PRICE_UNIT,
            "integration_status": data.get("integration_status"),
            "token_remaining_minutes": data.get("token_remaining_minutes"),
        }


class TaicangGasScalarSensor(_Base):
    """关键标量传感器。"""

    def __init__(self, coordinator, entry, key, cfg):
        super().__init__(coordinator, entry)
        name, unit, icon, device_class, state_class = cfg
        self._key = key
        self._attr_unique_id = f"{DOMAIN}_{key}_{entry.entry_id}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_native_unit_of_measurement = unit
        if device_class:
            self._attr_device_class = device_class
        if state_class:
            self._attr_state_class = getattr(SensorStateClass, state_class, None)

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        v = data.get(self._key)
        if self._key == "integration_status":
            return INTEGRATION_STATUS.get(v, v)
        return v


class TaicangGasTierSensor(_Base):
    """阶梯额度/价格传感器。"""

    def __init__(self, coordinator, entry, key, cfg):
        super().__init__(coordinator, entry)
        name, unit, icon = cfg
        self._key = key
        self._attr_unique_id = f"{DOMAIN}_{key}_{entry.entry_id}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self):
        tier = (self.coordinator.data or {}).get("tier") or {}
        return tier.get(self._key)
