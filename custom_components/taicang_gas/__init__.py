"""太仓华润燃气集成初始化。

令牌策略：20 分钟定时 doRefreshToken 滑动续期；失败后 2 分钟快速重试；
两个令牌都写回配置条目。只有连续刷新失败才判定不可用。
"""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .api import TaicangGasApi, TokenExpiredError
from .const import (
    CONF_BO_TOKEN,
    CONF_CONS_NO,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    PLATFORMS,
    TOKEN_REFRESH_INTERVAL,
    TOKEN_RETRY_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置集成。"""
    hass.data.setdefault(DOMAIN, {})

    cons_no = entry.data[CONF_CONS_NO]
    bo_token = entry.data[CONF_BO_TOKEN]
    refresh_token = entry.data[CONF_REFRESH_TOKEN]

    async def on_token_refresh(new_rt: str, new_bo: str) -> None:
        """刷新后把两个令牌都写回配置（refresh-token 一次性，缺一断链）。"""
        new_data = {**entry.data}
        new_data[CONF_REFRESH_TOKEN] = new_rt
        new_data[CONF_BO_TOKEN] = new_bo
        hass.config_entries.async_update_entry(entry, data=new_data)

    session = async_get_clientsession(hass)
    api = TaicangGasApi(
        bo_token, refresh_token, cons_no,
        on_token_refresh=on_token_refresh, session=session,
    )

    hass.data[DOMAIN][entry.entry_id] = {"api": api, "token_dead": False}

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # ---- 令牌自动刷新定时器 ----
    async def do_refresh(_now=None, _retry: int = 0):
        try:
            await api.async_refresh_token()
            hass.data[DOMAIN][entry.entry_id]["token_dead"] = False
        except TokenExpiredError as e:
            hass.data[DOMAIN][entry.entry_id]["token_dead"] = True
            _LOGGER.error("令牌失效，需重新抓包: %s", e)
            # 失效后 2 分钟再试一次，避免网络抖动误判
            if _retry < 1:
                def _schedule_retry(now):
                    # async_call_later 不 await 回调返回的协程，需显式创建任务
                    hass.async_create_task(do_refresh(now, _retry + 1))
                async_call_later(hass, TOKEN_RETRY_INTERVAL, _schedule_retry)
        except Exception as e:
            _LOGGER.warning("令牌刷新异常（下个周期重试）: %s", e)

    # 定时刷新（20 分钟 < bo 30 分钟 < refresh 45 分钟）
    unsub = async_track_time_interval(hass, do_refresh, TOKEN_REFRESH_INTERVAL)
    hass.data[DOMAIN][entry.entry_id]["unsub_refresh"] = unsub

    # 启动后延迟 10 秒先刷一次，尽快把抓包时的旧令牌换成新鲜令牌
    def _first_refresh(_now):
        hass.async_create_task(do_refresh(_now))

    entry.async_on_unload(async_call_later(hass, 10, _first_refresh))
    entry.async_on_unload(unsub)

    _LOGGER.info("太仓华润燃气集成已加载（户号 %s，20 分钟自动续期）", cons_no[-4:])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
