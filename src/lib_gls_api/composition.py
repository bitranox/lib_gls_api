"""Builds the client and its transport from the settings; the one module that knows every adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .adapters.auth import BasicAuthenticator, OAuthAuthenticator, TokenEndpoint
from .adapters.clock import SystemClock
from .adapters.http import HttpxSender, ssl_context
from .adapters.transport import GlsEndpoint, ShipItTransport, TransportPolicy
from .application.operations import ExchangeLimits
from .application.retry import RetryPolicy
from .client import ClientDefaults, GlsClient
from .domain.credentials import BasicCredentials
from .domain.errors import ConfigurationError, FieldProblem
from .models.shipments import ReturnLabels

if TYPE_CHECKING:
    import ssl
    from collections.abc import Callable

    from .application.ports import Authenticator, Clock, HttpSender
    from .config import GlsSettings, HttpSettings

__all__ = ["ClientOverrides", "create_client", "create_transport"]


@dataclass(frozen=True, slots=True)
class ClientOverrides:
    """What a test replaces; None keeps the real thing.

    Attributes:
        clock: Time and sleeping.
        jitter: Returns a number in [0, 1) that spreads each wait before a retry.
    """

    clock: Clock | None = None
    jitter: Callable[[], float] | None = None


def create_client(settings: GlsSettings, *, overrides: ClientOverrides | None = None) -> GlsClient:
    """Build the client, with the settings as the defaults of its calls.

    Nothing is sent yet.

    Args:
        settings: The settings.
        overrides: What a test replaces.

    Returns:
        The client; close it, or use it in a ``with`` block.

    Raises:
        ConfigurationError: A key a client needs is missing, or a file named there cannot be read.
    """
    defaults = ClientDefaults(
        contact_id=settings.contact_id,
        middleware=settings.middleware,
        identifier=settings.identifier,
        printing=ReturnLabels.of(settings.labels.format, template=settings.labels.template),
        max_shop_bytes=settings.http.max_shop_bytes,
    )
    return GlsClient(create_transport(settings, overrides=overrides), defaults=defaults)


def create_transport(settings: GlsSettings, *, overrides: ClientOverrides | None = None) -> ShipItTransport:
    """Build the transport.

    Args:
        settings: The settings.
        overrides: What a test replaces.

    Returns:
        The transport; the caller closes it.

    Raises:
        ConfigurationError: A key a client needs is missing, or a file named there cannot be read.
    """
    given = overrides or ClientOverrides()
    credentials = settings.credentials()
    clock = given.clock or SystemClock()
    retry = _retry_policy(settings.http, jitter=given.jitter)
    sender = HttpxSender(connect_timeout=settings.http.connect_timeout, verify=_verify(settings))
    authenticator: Authenticator
    if isinstance(credentials, BasicCredentials):
        authenticator = BasicAuthenticator(credentials)
    else:
        authenticator = OAuthAuthenticator(credentials, endpoint=_token_endpoint(settings), sender=sender, clock=clock, retry=retry)
    return _transport(settings, sender=sender, authenticator=authenticator, clock=clock, retry=retry)


def _transport(settings: GlsSettings, *, sender: HttpSender, authenticator: Authenticator, clock: Clock, retry: RetryPolicy) -> ShipItTransport:
    http = settings.http
    return ShipItTransport(
        # missing() has refused settings without these two.
        GlsEndpoint(base_url=settings.base_url or "", path_prefix=settings.path_prefix or "/", requester=settings.requester),
        sender=sender,
        authenticator=authenticator,
        policy=TransportPolicy(
            limits=ExchangeLimits(timeout=http.request_timeout, max_bytes=http.max_answer_bytes),
            download_limits=ExchangeLimits(timeout=http.shop_list_timeout, max_bytes=http.max_shop_list_bytes),
            call_timeout=http.call_timeout,
            retry=retry,
        ),
        clock=clock,
    )


def _retry_policy(http: HttpSettings, *, jitter: Callable[[], float] | None) -> RetryPolicy:
    policy = RetryPolicy(max_retries=http.max_retries, backoff_base=http.backoff_base, backoff_cap=http.backoff_cap)
    return policy if jitter is None else RetryPolicy(max_retries=http.max_retries, backoff_base=http.backoff_base, backoff_cap=http.backoff_cap, jitter=jitter)


def _token_endpoint(settings: GlsSettings) -> TokenEndpoint:
    return TokenEndpoint(
        url=settings.token_url or "",
        style=settings.token_auth,
        scope=settings.scope,
        timeout=settings.http.token_timeout,
        lifetime=settings.token_lifetime,
        margin=settings.refresh_margin,
    )


def _verify(settings: GlsSettings) -> ssl.SSLContext:
    try:
        return ssl_context(settings.ca_file)
    except OSError as error:
        problem = FieldProblem(field="gls.ca_file", message=f"cannot be used ({type(error).__name__})")
        if settings.ca_file is None:
            raise
    raise ConfigurationError("the [gls] configuration is not complete", problems=[problem])
