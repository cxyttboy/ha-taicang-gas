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
        """滑动续期：用当前 bo + refresh 换一对全新令牌。

        refresh-token 一次性，刷新后旧令牌立即失效，因此新令牌必须写回配置。
        带重试，彻底失败抛 TokenExpiredError。
        """
        last_error: Optional[Exception] = None
        for attempt in range(1, TOKEN_REFRESH_RETRIES + 1):
            try:
                async with self._session.get(
                    f"{BASE_URL}{API_REFRESH_TOKEN}",
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    if resp.status != 200:
                        raise Exception(f"HTTP {resp.status}")
                    data = await resp.json(content_type=None)

                if not self._is_success(data):
                    msg = str(data.get("msg", ""))
                    raise TokenExpiredError(f"令牌刷新失败: {msg}")

                result = data.get("dataResult") or {}
                new_bo = result.get("bo-token") or result.get("boToken")
                new_rt = result.get("refresh-token") or result.get("refreshToken")
                if not new_bo or not new_rt:
                    raise Exception("刷新响应缺少令牌字段")

                self.bo_token = new_bo
                self.refresh_token = new_rt
                self._last_refresh_ok = time.time()
                self._dead_since = None

                if self._on_token_refresh:
                    await self._on_token_refresh(new_rt, new_bo)

                _LOGGER.info("令牌刷新成功（剩余 %s 分钟）", self.token_remaining_minutes())
                return {"bo": new_bo, "rt": new_rt}

            except TokenExpiredError:
                raise
            except Exception as e:
                last_error = e
                _LOGGER.warning("令牌刷新第 %d/%d 次失败: %s", attempt, TOKEN_REFRESH_RETRIES, e)
                if attempt < TOKEN_REFRESH_RETRIES:
                    await asyncio.sleep(3)

        if self._dead_since is None:
            self._dead_since = time.time()
        raise TokenExpiredError(f"令牌刷新连续失败: {last_error}")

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
