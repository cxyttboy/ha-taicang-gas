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
        # HA 2024.11+ 中 OptionsFlow.config_entry 是只读 property，不能自行赋值
        return TaicangGasOptionsFlow()


class TaicangGasOptionsFlow(config_entries.OptionsFlow):
    """选项流程：可更新过期令牌，以及刷新周期、阶梯参数。"""

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        d = self.config_entry.data
        o = self.config_entry.options
        pick = lambda key, default: o.get(key, d.get(key, default))

        if user_input is not None:
            new_bo = str(user_input.get(CONF_BO_TOKEN) or "").strip()
            new_rt = str(user_input.get(CONF_REFRESH_TOKEN) or "").strip()
            cons_no = str(user_input.get(CONF_CONS_NO) or d.get(CONF_CONS_NO, "")).strip()

            # 令牌与其它选项统一写入 options：async_create_entry 一定触发 reload，
            # 避免直接修改 entry.data 在 OptionsFlow 中被延后导致提交后不生效。
            options = {
                k: v for k, v in user_input.items()
                if k not in (CONF_CONS_NO, CONF_BO_TOKEN, CONF_REFRESH_TOKEN)
            }
            if cons_no:
                options[CONF_CONS_NO] = cons_no
            # 保留 options 中已生效的令牌，避免仅修改参数时被清空
            for key in (CONF_BO_TOKEN, CONF_REFRESH_TOKEN):
                if o.get(key):
                    options[key] = o[key]
            if new_bo or new_rt:
                if not (new_bo and new_rt):
                    errors["base"] = "invalid_token"
                else:
                    api = TaicangGasApi(
                        new_bo, new_rt, cons_no,
                        session=async_get_clientsession(self.hass),
                    )
                    try:
                        # 验证令牌有效（H5 不调用 doRefreshToken，回退业务接口探活）
                        await api.async_refresh_token()
                    except TokenExpiredError:
                        errors["base"] = "invalid_token"
                    except Exception as e:
                        _LOGGER.warning("选项流程令牌验证失败: %s", e)
                        errors["base"] = "cannot_connect"
                    else:
                        options[CONF_BO_TOKEN] = api.bo_token
                        options[CONF_REFRESH_TOKEN] = api.refresh_token
                        options[CONF_CONS_NO] = cons_no

            if not errors:
                return self.async_create_entry(title="", data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Optional(CONF_CONS_NO, default=d.get(CONF_CONS_NO, "")): str,
                vol.Optional(CONF_BO_TOKEN, default=""): str,
                vol.Optional(CONF_REFRESH_TOKEN, default=""): str,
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
            errors=errors,
        )
