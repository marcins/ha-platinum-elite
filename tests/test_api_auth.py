"""Credential generation tests."""

import re

from custom_components.platinum_elite.api.auth import _generate_credentials


def test_generated_credentials_format() -> None:
    username, password = _generate_credentials()
    assert re.fullmatch(r"[0-9a-f]{16}_\d{13}", username)
    assert re.fullmatch(r"[0-9a-f]{32}", password)


def test_username_does_not_reveal_password() -> None:
    username, password = _generate_credentials()
    assert username.split("_")[0] not in password


def test_generated_credentials_are_unique() -> None:
    generated = [_generate_credentials() for _ in range(50)]
    assert len({u for u, _ in generated}) == 50
    assert len({p for _, p in generated}) == 50
