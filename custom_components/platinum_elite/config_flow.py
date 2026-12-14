"""Config flow for Platinum Elite."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig
from homeassistant.util.ssl import get_default_context

from .api import (
    AuthError,
    CannotConnect,
    Credentials,
    PairingError,
    PlatinumEliteClient,
    PlatinumEliteError,
    create_user,
    is_terminal_auth_error,
)
from .api.const import (
    is_legacy_identity,
    is_valid_serial,
    is_valid_thing_name,
    is_valid_username,
)
from .const import CONF_SERIAL, CONF_THING_NAME, DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"
CONF_CREDENTIALS = "credentials"

PAIR_SCHEMA = vol.Schema({vol.Required(CONF_CODE): str})
IMPORT_SCHEMA = vol.Schema(
    {vol.Required(CONF_CREDENTIALS): TextSelector(TextSelectorConfig(multiline=True))}
)
REQUIRED_KEYS = ("username", "password", "thing_name", "serial")


def _serial_matches(system: dict[str, Any], credentials: Credentials) -> bool:
    """True when the tablet's own system shadow reports the supplied serial.

    The serial becomes the entry's unique ID, so an import must not be able to
    claim another system's serial.
    """
    state = system.get("state") if isinstance(system, dict) else None
    reported = state.get("reported") if isinstance(state, dict) else None
    serial = reported.get("serialNumberId") if isinstance(reported, dict) else None
    return serial is not None and str(serial) == credentials.serial


UNPAIR_CHECKS = 3
UNPAIR_CHECK_DELAY = 1.0


async def _tablets_or_none(client: PlatinumEliteClient) -> list[str] | None:
    try:
        return await client.list_tablets(wait=5.0)
    except PlatinumEliteError:
        return None


class PlatinumEliteConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Platinum Elite."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._user: tuple[str, str] | None = None
        # Whether the last successful pairing added an association that was
        # not there before (so it is ours to undo if the flow then aborts),
        # or None when that could not be established.
        self._new_association: bool | None = None
        # Whether reauth moved the entry to a new identity.
        self._replaced_identity = False

    def _client(self, credentials: Credentials) -> PlatinumEliteClient:
        return PlatinumEliteClient(
            async_get_clientsession(self.hass),
            credentials,
            ssl_context=get_default_context(),
        )

    async def _async_pair(
        self, code: str, credentials: Credentials | None = None
    ) -> Credentials:
        """Pair using ``credentials`` or a Cognito user created once per flow."""
        fresh = credentials is None
        if credentials is None:
            if self._user is None:
                self._user = await create_user()
            credentials = Credentials(*self._user)
        async with self._client(credentials) as client:
            before = await _tablets_or_none(client)
            await client.pair(code)
        if fresh:
            # A user created in this flow has no earlier pairings.
            self._new_association = True
        elif before is not None:
            self._new_association = credentials.thing_name not in before
        else:
            self._new_association = None
        return credentials

    async def _async_undo_pairing(self, credentials: Credentials) -> bool:
        """Remove a pairing this flow just made; True once it is gone.

        The tablet sends no reply to an unpair request, so success means the
        tablet list no longer names it.
        """
        thing = credentials.thing_name
        if not thing:
            return False
        try:
            async with self._client(credentials) as client:
                await client.unpair(thing)
                for _ in range(UNPAIR_CHECKS):
                    await asyncio.sleep(UNPAIR_CHECK_DELAY)
                    if thing not in await client.list_tablets(wait=5.0):
                        return True
        except Exception as err:  # best effort; the abort message covers it
            _LOGGER.warning("Could not remove the extra pairing: %s", err)
            return False
        _LOGGER.warning("The tablet still lists the extra pairing")
        return False

    async def _async_abort_after_pair(
        self, credentials: Credentials, reason: str
    ) -> ConfigFlowResult:
        """Abort after a successful pairing that Home Assistant cannot use.

        The tablet now lists a pairing that no entry will use. Undo it when
        this flow made it; when that fails, or it is unclear whether this
        flow made it, tell the user to check the tablet. A pairing that was
        already there is left alone.
        """
        if self._new_association is False:
            return self.async_abort(reason=reason)
        if self._new_association and await self._async_undo_pairing(credentials):
            return self.async_abort(reason=reason)
        return self.async_abort(reason=f"{reason}_cleanup")

    def _serial_configured(self, serial: str | None) -> bool:
        return any(
            entry.unique_id == serial
            for entry in self._async_current_entries(include_ignore=True)
        )

    async def _async_reauth_pair(self, code: str, existing: Credentials) -> Credentials:
        """Re-pair with the stored identity, or a fresh one if it was rejected.

        Reauth also runs after the tablet removes us, when the stored identity
        still works; reusing it avoids leaving an orphan on the tablet. When
        Cognito rejects it (user deleted, password invalid) a new identity is
        created. Login happens before the pair request is published, so the
        code has not been used yet.
        """
        if is_legacy_identity(existing.username, existing.password):
            # Older versions put half the password in the username, which
            # the tablet and topics expose; replace it rather than reuse it.
            _LOGGER.info("Replacing an identity from an older version")
            self._replaced_identity = True
            return await self._async_pair(code)
        try:
            return await self._async_pair(code, existing)
        except AuthError as err:
            if not is_terminal_auth_error(err):
                raise
            _LOGGER.info("Stored identity was rejected; pairing a new one")
        self._replaced_identity = True
        return await self._async_pair(code)

    @staticmethod
    def _pair_error(err: Exception) -> str:
        if isinstance(err, PairingError):
            return "invalid_code"
        if isinstance(err, (CannotConnect, AuthError)):
            return "cannot_connect"
        _LOGGER.exception("Unexpected error while pairing", exc_info=err)
        return "unknown"

    async def _async_create(self, credentials: Credentials) -> ConfigFlowResult:
        await self.async_set_unique_id(credentials.serial)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Platinum Elite", data=credentials.to_dict()
        )

    # -- user --------------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        # ``show_advanced_options`` is deprecated and always True in this HA
        # version, so the menu is always shown.
        return self.async_show_menu(step_id="user", menu_options=["pair", "import"])

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_CODE].strip()
            if not re.fullmatch(r"\d{6}", code):
                errors["base"] = "invalid_code"
            else:
                try:
                    credentials = await self._async_pair(code)
                except Exception as err:
                    errors["base"] = self._pair_error(err)
                else:
                    if self._serial_configured(credentials.serial):
                        return await self._async_abort_after_pair(
                            credentials, "already_configured"
                        )
                    return await self._async_create(credentials)
        return self.async_show_form(
            step_id="pair", data_schema=PAIR_SCHEMA, errors=errors
        )

    # -- import ------------------------------------------------------------

    async def async_step_import(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                credentials = self._parse_credentials(user_input[CONF_CREDENTIALS])
            except ValueError:
                errors["base"] = "invalid_credentials"
            else:
                if self._identity_in_use(credentials.username):
                    errors["base"] = "identity_in_use"
                    return self.async_show_form(
                        step_id="import", data_schema=IMPORT_SCHEMA, errors=errors
                    )
                try:
                    async with self._client(credentials) as client:
                        tablets = await client.list_tablets()
                        if credentials.thing_name in tablets:
                            system = await client.get_shadow("system")
                        else:
                            system = None
                except AuthError:
                    errors["base"] = "invalid_auth"
                except PlatinumEliteError:
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error while importing")
                    errors["base"] = "unknown"
                else:
                    if system is None or not _serial_matches(system, credentials):
                        errors["base"] = "tablet_not_found"
                    elif self._identity_in_use(credentials.username):
                        # Another flow may have added it while we were waiting.
                        errors["base"] = "identity_in_use"
                    else:
                        return await self._async_create(credentials)
        return self.async_show_form(
            step_id="import",
            # Never echo submitted credentials back into the form.
            data_schema=IMPORT_SCHEMA,
            errors=errors,
        )

    def _identity_in_use(self, username: str) -> bool:
        """True if another entry already connects with this identity.

        The MQTT client ID is derived from the username, and AWS IoT drops
        an existing connection when another connects with the same ID, so two
        entries sharing an identity would keep disconnecting each other.
        """
        return any(
            entry.data.get("username") == username
            for entry in self._async_current_entries(include_ignore=False)
        )

    @staticmethod
    def _parse_credentials(text: str) -> Credentials:
        try:
            raw = json.loads(text)
        except ValueError as err:
            raise ValueError("not JSON") from err
        if not isinstance(raw, dict) or any(
            not raw.get(key) or not isinstance(raw[key], (str, int))
            for key in REQUIRED_KEYS
        ):
            raise ValueError("missing keys")
        credentials = Credentials(
            username=str(raw["username"]),
            password=str(raw["password"]),
            identity_id=raw.get("identity_id"),
            thing_name=str(raw[CONF_THING_NAME]),
            serial=str(raw[CONF_SERIAL]),
        )
        if not (
            is_valid_username(credentials.username)
            and is_valid_thing_name(credentials.thing_name)
            and is_valid_serial(credentials.serial)
        ):
            raise ValueError("malformed identifiers")
        return credentials

    # -- reauth ------------------------------------------------------------

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_CODE].strip()
            if not re.fullmatch(r"\d{6}", code):
                errors["base"] = "invalid_code"
            else:
                try:
                    credentials = await self._async_reauth_pair(
                        code, Credentials.from_dict(dict(entry.data))
                    )
                except Exception as err:
                    errors["base"] = self._pair_error(err)
                else:
                    if credentials.serial != entry.unique_id:
                        return await self._async_abort_after_pair(
                            credentials, "wrong_device"
                        )
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates=credentials.to_dict(),
                        reason=(
                            "reauth_replaced_identity"
                            if self._replaced_identity
                            else "reauth_successful"
                        ),
                    )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=PAIR_SCHEMA, errors=errors
        )
