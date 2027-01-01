"""华润燃气微网厅 API 客户端。

核心：doRefreshToken 靠 bo-token + refresh-token 两个头滑动续期，
不需要微信小程序 code。刷新后两个令牌都写回配置（refresh-token 一次性，
只写回一个会导致下次刷新断链）。
"""

import asyncio
import base64
import json
import logging
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Optional

import aiohttp

from .const import (
    API_GET_BILL_DETAIL,
    API_GET_BILL_LIST,
    API_GET_CHART,
    API_GET_METER_INFO,
    API_QUERY_ARREARS,
    API_QUERY_CONSUMER,
    API_QUERY_PAY_HISTORY,
    API_REFRESH_TOKEN,
    BASE_URL,
    TOKEN_REFRESH_RETRIES,
)

_LOGGER = logging.getLogger(__name__)

# 微网厅 H5 浏览器请求头（实测必须带 Origin/Referer）
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
        "Mobile/15E148 Safari/604.1"
    ),
    "Content-Type": "application/json;charset=UTF-8",
    "Origin": "https://mbhapp.crcgas.com",
    "Referer": "https://mbhapp.crcgas.com/",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class TokenExpiredError(Exception):
    """令牌彻底失效，需用户重新抓包。"""


class TaicangGasApi:
    """微网厅 API 客户端。"""

    def __init__(
        self,
        bo_token: str,
        refresh_token: str,
        cons_no: str,
        on_token_refresh: Optional[Callable[[str, str], Awaitable[None]]] = None,
        session: Optional[aiohttp.ClientSession] = None,
    ):
        self.bo_token = bo_token
        self.refresh_token = refresh_token
        self.cons_no = cons_no
        self._on_token_refresh = on_token_refresh
        self._session = session
        self._last_refresh_ok: float = 0.0
        self._dead_since: Optional[float] = None

    def _headers(self) -> dict:
        return {
            **BROWSER_HEADERS,
            "bo-token": self.bo_token,
            "refresh-token": self.refresh_token,
        }

    @staticmethod
    def _is_success(data: dict) -> bool:
        if not isinstance(data, dict):
            return False
        code = data.get("statusCode")
        return code is not None and str(code) in ("0", "200")

    def decode_exp(self, token: str, key: str = "exp") -> Optional[int]:
        """解 JWT 某个时间字段（秒或毫秒统一转秒）。"""
        try:
            part = token.split(".")[1]
            part += "=" * (-len(part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(part))
            value = payload.get(key)
            if value is None:
                return None
            value = int(value)
            if value > 1e12:
                value //= 1000
            return value
        except Exception:
            return None

    def token_remaining_minutes(self) -> Optional[int]:
        """bo-token 剩余分钟（诊断用，不暴露令牌内容）。"""
        exp = self.decode_exp(self.bo_token)
        if exp is None:
            return None
        return max(0, int((exp - int(time.time())) / 60))

    def refresh_token_remaining_minutes(self) -> Optional[int]:
        exp = self.decode_exp(self.refresh_token)
        if exp is None:
            return None
        return max(0, int((exp - int(time.time())) / 60))

    async def _request(self, path: str, params: Optional[dict] = None) -> Dict[str, Any]:
        url = f"{BASE_URL}{path}"
        try:
            async with self._session.get(
                url, headers=self._headers(), params=params,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    if resp.status in (401, 403):
                        raise TokenExpiredError(f"HTTP {resp.status}: 令牌已失效")
                    raise Exception(f"HTTP {resp.status}: {text[:120]}")
                data = await resp.json(content_type=None)
                if not self._is_success(data):
                    msg = data.get("msg", "")
                    if any(k in str(msg) for k in ("登录", "过期", "失效", "令牌")):
                        raise TokenExpiredError(str(msg))
                    raise Exception(f"接口返回失败: {msg}")
                return data
        except (TokenExpiredError, asyncio.TimeoutError):
            raise
        except Exception as e:
            raise Exception(f"请求异常 {path}: {e}") from e

    async def async_refresh_token(self) -> Dict[str, Any]:
        """校验/续期令牌，兼容微网厅 H5 与小程序两种渠道。

        实测微网厅 H5 前端（mbhapp.crcgas.com）并不调用 /public/doRefreshToken：
        它在 55 分钟后重新走微信 OAuth 拿 code，再调 getLoginInfo 换一对新令牌；
        业务请求头只带 bo-token + consNo，不使用 refresh-token。
        因此先尝试 doRefreshToken（小程序渠道可用），失败则回退为业务接口探活，
        只要当前 bo-token 仍能正常取数就视为校验通过，不再误报 invalid_token。
        """
        try:
            async with self._session.get(
                f"{BASE_URL}{API_REFRESH_TOKEN}",
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if self._is_success(data):
                        result = data.get("dataResult") or {}
                        new_bo = result.get("bo-token") or result.get("boToken")
                        new_rt = result.get("refresh-token") or result.get("refreshToken")
                        if new_bo and new_rt:
                            self.bo_token = new_bo
                            self.refresh_token = new_rt
                            self._last_refresh_ok = time.time()
                            self._dead_since = None
                            if self._on_token_refresh:
                                await self._on_token_refresh(new_rt, new_bo)
                            _LOGGER.info("令牌刷新成功（剩余 %s 分钟）", self.token_remaining_minutes())
                            return {"bo": new_bo, "rt": new_rt}
                    _LOGGER.debug("doRefreshToken 不适用当前渠道（%s），回退业务接口探活", data.get("msg"))
                else:
                    _LOGGER.debug("doRefreshToken HTTP %s，回退业务接口探活", resp.status)
        except Exception as e:
            _LOGGER.debug("doRefreshToken 不可用（%s），回退业务接口探活", e)

        # 回退：用业务接口验证当前 bo-token 是否有效
        try:
            await self.async_query_consumer()
        except TokenExpiredError:
            self._dead_since = time.time()
            raise TokenExpiredError("微网厅令牌已过期，请用 Reqable 重新抓包获取 bo-token")
        except Exception as e:
            raise Exception(f"令牌探活失败: {e}") from e

        self._last_refresh_ok = time.time()
        self._dead_since = None
        _LOGGER.info("令牌探活成功（bo-token 剩余 %s 分钟）", self.token_remaining_minutes())
        return {"bo": self.bo_token, "rt": self.refresh_token}

    # ---------------- 业务接口 ----------------
    async def async_query_arrears(self) -> dict:
        return (await self._request(API_QUERY_ARREARS, {"consNo": self.cons_no})).get("dataResult") or {}

    async def async_query_consumer(self) -> list:
        data = (await self._request(API_QUERY_CONSUMER)).get("dataResult") or []
        return data if isinstance(data, list) else []

    async def async_get_bill_list(self, page: int = 1, page_num: int = 24) -> list:
        data = (await self._request(API_GET_BILL_LIST, {
            "consNo": self.cons_no, "page": page, "pageNum": page_num,
        })).get("dataResult") or {}
        return data.get("data", []) if isinstance(data, dict) else []

    async def async_get_bill_detail(self, bill_ym: str, application_no: str) -> dict:
        data = (await self._request(API_GET_BILL_DETAIL, {
            "consNo": self.cons_no, "billYm": bill_ym, "applicationNo": application_no,
        })).get("dataResult") or []
        return data[0] if isinstance(data, list) and data else {}

    async def async_get_chart(self) -> dict:
        data = (await self._request(API_GET_CHART, {
            "consNo": self.cons_no, "page": 1, "pageNum": 12,
        })).get("dataResult") or {}
        return data if isinstance(data, dict) else {}

    async def async_query_pay_history(self, page: int = 1, page_num: int = 50) -> list:
        data = (await self._request(API_QUERY_PAY_HISTORY, {
            "consNo": self.cons_no, "page": page, "pageNum": page_num,
            "startYm": "2020-01", "endYm": "2100-12",
        })).get("dataResult") or []
        return data if isinstance(data, list) else []

    async def async_get_meter_info(self) -> list:
        data = (await self._request(API_GET_METER_INFO, {"consNo": self.cons_no})).get("dataResult") or []
        return data if isinstance(data, list) else []
