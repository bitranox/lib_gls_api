"""The credentials and the access token, with representations that hold no secret.

``eq=False`` keeps pytest and debuggers from printing the fields of two unequal credentials.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["AccessToken", "BasicCredentials", "OAuthCredentials"]

_REDACTED = "'***'"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class BasicCredentials:
    """User name and password of a GLS web backend or a local installation.

    Attributes:
        username: The user name; it holds no colon, which would end it on the wire.
        password: The password.

    Examples:
        >>> BasicCredentials(username="shop", password="s3cret")
        BasicCredentials(username='***', password='***')
        >>> BasicCredentials(username="a:b", password="s3cret")
        Traceback (most recent call last):
        ...
        ValueError: the user name must not hold a colon
    """

    username: str
    password: str

    def __post_init__(self) -> None:
        """Refuse a user name HTTP Basic cannot carry."""
        if ":" in self.username:
            raise ValueError("the user name must not hold a colon")

    def __repr__(self) -> str:
        """Hide both values."""
        return f"BasicCredentials(username={_REDACTED}, password={_REDACTED})"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class OAuthCredentials:
    """The client credentials of ShipIT Farm.

    Attributes:
        client_id: The client id.
        client_secret: The client secret.

    Examples:
        >>> OAuthCredentials(client_id="shop", client_secret="s3cret")
        OAuthCredentials(client_id='***', client_secret='***')
    """

    client_id: str
    client_secret: str

    def __repr__(self) -> str:
        """Hide both values."""
        return f"OAuthCredentials(client_id={_REDACTED}, client_secret={_REDACTED})"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class AccessToken:
    """An access token and when to replace it.

    Attributes:
        value: The token.
        renew_at: The monotonic time from which a new token is fetched.

    Examples:
        >>> AccessToken(value="s3cret", renew_at=240.0)
        AccessToken(value='***', renew_at=240.0)
    """

    value: str
    renew_at: float

    def __repr__(self) -> str:
        """Hide the token."""
        return f"AccessToken(value={_REDACTED}, renew_at={self.renew_at})"
