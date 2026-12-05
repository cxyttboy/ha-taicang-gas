"""太仓华润燃气配置流程。

首次配置需填：户号 + bo-token + refresh-token（从微网厅抓包获取）。
提交时验证令牌，成功后立即刷新一次换取新鲜令牌并持久化。
之后靠 doRefreshToken 自动续期，不再需要抓包。
"""

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TaicangGasApi, TokenExpiredError
from .const import (
    CONF_BILLING_CYCLE,
    CONF_BO_TOKEN,
    CONF_CONS_NO,
    CONF_REFRESH_TOKEN,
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
    PLATFORM_NAME,
)

_LOGGER = logging.getLogger(__name__)


class TaicangGasConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cons_no = str(user_input[CONF_CONS_NO]).strip()
            bo = str(user_input[CONF_BO_TOKEN]).strip()
            rt = str(user_input[CONF_REFRESH_TOKEN]).strip()

            await self.async_set_unique_id(cons_no)
            self._abort_if_unique_id_configured()

            api = TaicangGasApi(bo, rt, cons_no, session=async_get_clientsession(self.hass))
            try:
                # 先刷新：refresh-token（45 分钟）比 bo-token（30 分钟）寿命长，
                # 即使 bo-token 已过期，只要 refresh-token 还有效就能续上。
                # 刷新成功即证明令牌链有效，同时换取新鲜令牌持久化。
                await api.async_refresh_token()
            except TokenExpiredError:
                errors["base"] = "invalid_token"
            except Exception as e:
                _LOGGER.warning("配置验证失败: %s", e)
                errors["base"] = "cannot_connect"

            if not errors:
                data = {
                    **user_input,
                    CONF_CONS_NO: cons_no,
                    # 存刷新后的新鲜令牌（旧的一次性令牌已作废）
                    CONF_BO_TOKEN: api.bo_token,
                    CONF_REFRESH_TOKEN: api.refresh_token,
                }
                return self.async_create_entry(title=f"{PLATFORM_NAME} {cons_no[-4:]}", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_CONS_NO): str,
                vol.Required(CONF_BO_TOKEN): str,
                vol.Required(CONF_REFRESH_TOKEN): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=1)
                ),
                vol.Optional(CONF_TIER1_MAX, default=DEFAULT_TIER1_MAX): vol.Coerce(float),
                vol.Optional(CONF_TIER1_PRICE, default=DEFAULT_TIER1_PRICE): vol.Coerce(float),
                vol.Optional(CONF_TIER2_MAX, default=DEFAULT_TIER2_MAX): vol.Coerce(float),
                vol.Optional(CONF_TIER2_PRICE, default=DEFAULT_TIER2_PRICE): vol.Coerce(float),
                vol.Optional(CONF_TIER3_PRICE, default=DEFAULT_TIER3_PRICE): vol.Coerce(float),
                vol.Optional(CONF_BILLING_CYCLE, default=DEFAULT_BILLING_CYCLE): str,
            }),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TaicangGasOptionsFlow(config_entry)


class TaicangGasOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self.config_entry = config_entry

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        d = self.config_entry.data
        o = self.config_entry.options
        pick = lambda key, default: o.get(key, d.get(key, default))

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Optional(CONF_SCAN_INTERVAL, default=pick(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)): vol.All(
                    vol.Coerce(int), vol.Range(min=1)
                ),
                vol.Optional(CONF_TIER1_MAX, default=pick(CONF_TIER1_MAX, DEFAULT_TIER1_MAX)): vol.Coerce(float),
                vol.Optional(CONF_TIER1_PRICE, default=pick(CONF_TIER1_PRICE, DEFAULT_TIER1_PRICE)): vol.Coerce(float),
                vol.Optional(CONF_TIER2_MAX, default=pick(CONF_TIER2_MAX, DEFAULT_TIER2_MAX)): vol.Coerce(float),
                vol.Optional(CONF_TIER2_PRICE, default=pick(CONF_TIER2_PRICE, DEFAULT_TIER2_PRICE)): vol.Coerce(float),
                vol.Optional(CONF_TIER3_PRICE, default=pick(CONF_TIER3_PRICE, DEFAULT_TIER3_PRICE)): vol.Coerce(float),
                vol.Optional(CONF_BILLING_CYCLE, default=pick(CONF_BILLING_CYCLE, DEFAULT_BILLING_CYCLE)): str,
            }),
        )
