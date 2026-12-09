"""Exceptions raised by the Platinum Elite protocol client."""

from __future__ import annotations


class PlatinumEliteError(Exception):
    """Base class for all errors from this package."""


class AuthError(PlatinumEliteError):
    """Cognito sign-up, login, identity or device authorisation failed."""


class PairingError(PlatinumEliteError):
    """The tablet rejected the pairing code, or no reply arrived."""


class CannotConnect(PlatinumEliteError):
    """The MQTT connection could not be established or timed out."""
