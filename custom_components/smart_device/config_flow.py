"""配置流程。

登录与重新认证都在这里完成。登录成功后不再选择单个设备——一个条目接管
该账号下的全部设备。API 实例复用 Home Assistant 的共享 aiohttp 会话，
因此流程结束后不会遗留未关闭的连接池。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CannotConnect, InvalidAuth, SmartDeviceAPI
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PHONE_PREFIX = "+86-"
PHONE_LENGTH = 11
_NON_DIGIT = re.compile(r"\D")


class InvalidPhone(ValueError):
    """手机号格式不合法。"""


def normalize_phone(raw: str) -> str:
    """把各种写法的手机号统一成 ``+86-<11 位数字>``。

    兼容 ``13800138000``、``+86-13800138000``、``+8613800138000``、
    ``8613800138000``、``013800138000`` 以及带空格或横线的写法。
    """
    digits = _NON_DIGIT.sub("", raw)
    if digits.startswith("86"):
        digits = digits[2:]
    digits = digits.lstrip("0")
    if len(digits) != PHONE_LENGTH:
        raise InvalidPhone(f"手机号应为 {PHONE_LENGTH} 位，实际 {len(digits)} 位")
    return f"{PHONE_PREFIX}{digits}"


class SmartDeviceConfigFlow(ConfigFlow, domain=DOMAIN):
    """闪优物联配置流程。"""

    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """账号登录。成功后接管该账号下的全部设备。"""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                phone = normalize_phone(user_input[CONF_USERNAME])
            except InvalidPhone:
                errors["base"] = "invalid_phone"
            else:
                api = SmartDeviceAPI(
                    session=async_get_clientsession(self.hass),
                    username=phone,
                    password=user_input[CONF_PASSWORD],
                )

                try:
                    await api.async_login()
                    devices = await api.async_get_devices()
                except InvalidAuth:
                    errors["base"] = "invalid_auth"
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001 - 兜底，避免流程卡死
                    _LOGGER.exception("登录时发生未预期错误")
                    errors["base"] = "unknown"
                else:
                    if not devices:
                        return self.async_abort(reason="no_devices")

                    await self.async_set_unique_id(phone)
                    self._abort_if_unique_id_configured()

                    # 迁移过来的旧条目可能保留了设备级 unique_id，
                    # 这里再按账号比对一次，避免同一账号重复添加。
                    for existing in self._async_current_entries():
                        if existing.data.get(CONF_USERNAME) == phone:
                            return self.async_abort(reason="already_configured")

                    return self.async_create_entry(
                        title=phone,
                        data={
                            CONF_USERNAME: phone,
                            CONF_PASSWORD: user_input[CONF_PASSWORD],
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME,
                        default=(user_input or {}).get(CONF_USERNAME, ""),
                    ): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """凭据失效时由 Home Assistant 触发。"""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """更新账号密码。"""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                phone = normalize_phone(user_input[CONF_USERNAME])
            except InvalidPhone:
                errors["base"] = "invalid_phone"
            else:
                api = SmartDeviceAPI(
                    session=async_get_clientsession(self.hass),
                    username=phone,
                    password=user_input[CONF_PASSWORD],
                )

                try:
                    await api.async_login()
                except InvalidAuth:
                    errors["base"] = "invalid_auth"
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("重新认证时发生未预期错误")
                    errors["base"] = "unknown"
                else:
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            **entry.data,
                            CONF_USERNAME: phone,
                            CONF_PASSWORD: user_input[CONF_PASSWORD],
                        },
                    )
                    return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME,
                        default=entry.data.get(CONF_USERNAME, ""),
                    ): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )
