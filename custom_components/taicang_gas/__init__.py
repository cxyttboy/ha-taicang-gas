"""太仓华润燃气集成初始化。

令牌策略：微网厅 H5 令牌约 55~60 分钟有效，且 H5 前端没有可供无头续期的
refresh 接口（到期需重走微信 OAuth 授权）。因此每 20 分钟做一次令牌探活，
尝试 doRefreshToken 续期（兼容小程序渠道），不可用时以业务接口探活为准；
确已过期时置 token_dead 并等待用户重新抓包。
"""

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .api import TaicangGasApi, TokenExpiredError
from .const import (
    CONF_BO_TOKEN,
    CONF_CONS_NO,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    PLATFORMS,
    TOKEN_REFRESH_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置集成。"""
    hass.data.setdefault(DOMAIN, {})

    # 「重新配置」写入 options，首次配置写入 data；两边都支持且 options 优先
    cons_no = entry.options.get(CONF_CONS_NO) or entry.data[CONF_CONS_NO]
    bo_token = entry.options.get(CONF_BO_TOKEN) or entry.data[CONF_BO_TOKEN]
    refresh_token = entry.options.get(CONF_REFRESH_TOKEN) or entry.data[CONF_REFRESH_TOKEN]

    async def on_token_refresh(new_rt: str, new_bo: str) -> None:
        """刷新后把两个令牌都写回配置（data 与 options 同步，缺一断链）。"""
        new_data = {**entry.data, CONF_REFRESH_TOKEN: new_rt, CONF_BO_TOKEN: new_bo}
        new_options = {**entry.options, CONF_REFRESH_TOKEN: new_rt, CONF_BO_TOKEN: new_bo}
        hass.config_entries.async_update_entry(entry, data=new_data, options=new_options)

    session = async_get_clientsession(hass)
    api = TaicangGasApi(
        bo_token, refresh_token, cons_no,
        on_token_refresh=on_token_refresh, session=session,
    )

    hass.data[DOMAIN][entry.entry_id] = {"api": api, "token_dead": False}

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # ---- 令牌探活 / 续期定时器 ----
    async def do_refresh(_now=None):
        try:
            await api.async_refresh_token()
            hass.data[DOMAIN][entry.entry_id]["token_dead"] = False
        except TokenExpiredError as e:
            hass.data[DOMAIN][entry.entry_id]["token_dead"] = True
            _LOGGER.error("令牌失效，需重新抓包: %s", e)
        except Exception as e:
            _LOGGER.warning("令牌探活异常（下个周期重试）: %s", e)

    # 每 20 分钟探活一次（bo-token 约 60 分钟有效）
    unsub = async_track_time_interval(hass, do_refresh, TOKEN_REFRESH_INTERVAL)
    hass.data[DOMAIN][entry.entry_id]["unsub_refresh"] = unsub
    entry.async_on_unload(unsub)

    # 启动后立即在事件循环内探活一次，避免回调跨线程调用
    hass.async_create_task(do_refresh())

    _LOGGER.info("太仓华润燃气集成已加载（户号 %s，20 分钟令牌探活）", cons_no[-4:])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
