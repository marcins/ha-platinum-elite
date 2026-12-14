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


class SubscriptionRefused(CannotConnect):
    """The broker refused a subscription (not authorised for that topic)."""


class StaleShadow(PlatinumEliteError):
    """A full shadow document older than data already received."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Outdated {name} shadow document")
        self.name = name


class InvalidShadow(PlatinumEliteError):
    """A shadow message would leave the cache with data that does not parse."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Invalid data for shadow {name}")
        self.name = name
