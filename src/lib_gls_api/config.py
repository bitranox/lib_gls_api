"""The ``[gls]`` configuration: read with lib_layered_config, checked once at the boundary.

:func:`get_config` reads every layer (the bundled defaults, then app, host, user, ``.env`` and
environment); :func:`load_settings` turns the ``[gls]`` section into a :class:`GlsSettings`.

``.env`` is searched upward from the working directory, so any folder above can hold one. The keys
that decide where the credentials go and whose certificate is trusted there (``base_url``,
``path_prefix``, ``token_url``, ``ca_file``) are taken from a ``.env`` only when it also holds the
secret itself; otherwise the settings are refused.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self, cast

import httpx2
from lib_layered_config import Config, Layer, read_config
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, SecretStr, StringConstraints, ValidationError, model_validator

from . import __init__conf__
from .domain.credentials import BasicCredentials, OAuthCredentials
from .domain.enums import AuthMethod, LabelFormat, TemplateSet, TokenAuthStyle
from .domain.errors import ConfigurationError, FieldProblem, problem_line
from .domain.text import first_forbidden, shown_character
from .domain.timeouts import MAX_TIMEOUT_SECONDS
from .domain.urls import HTTPS_OR_LOOPBACK_RULE, is_https_or_loopback

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = [
    "GlsSettings",
    "HttpSettings",
    "LabelSettings",
    "get_config",
    "get_default_config_path",
    "load_settings",
    "settings_from_section",
]

_KIB = 1024
_GIB = 1024**3
_MAX_SECRET_FILE_BYTES = 64 * _KIB
#: A path of URL characters: no query, fragment, blank, backslash or percent sign.
_URL_PATH = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@/-]*")
#: A host name, an IPv4 address or a bracketed IPv6 address, and a port: nothing two URL parsers
#: could read as two different hosts.
_AUTHORITY = re.compile(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?")
_REQUESTER = re.compile(r"[\x20-\x7e]{1,100}")


def _setting(value: object) -> object:
    # The environment and .env layers read digits as a number and true/false as a flag, so a
    # contact ID or a password of digits arrives as an int. Both are written back exactly: a
    # number whose text would change (a leading zero, an exponent) is left as text there. A flag
    # is not, since True, TRUE and true arrive alike.
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("was read as a true/false value; set it in a configuration file in quotes, or use the _file key for a secret")
    if isinstance(value, (int, float)):
        return str(value)
    return value


def _setting_text(value: object) -> object:
    value = _setting(value)
    if isinstance(value, str) and any("\ud800" <= char <= "\udfff" for char in value):
        # A byte the environment could not decode; the encoder's own error would quote the secret.
        raise ValueError("is not valid UTF-8 text")
    return value


def _is_reachable_name(url: str, *, host: str) -> bool:
    """Return whether the HTTP client accepts the host; else each request fails, without being sent."""
    try:
        httpx2.URL(url)
        host.encode("idna")  # what the name lookup does with it: no empty label, none above 63 characters
    except (httpx2.InvalidURL, ValueError):
        return False
    return True


def _checked_url(text: str | None, *, path_allowed: bool) -> str | None:
    if text is None:
        return None
    if not text.isascii() or not text.isprintable() or " " in text:
        # urlsplit drops a line break without a word, so the text would name another host than it shows.
        raise ValueError("holds a blank or a character that does not belong in a URL")
    try:
        parts = urllib.parse.urlsplit(text)
        valid = is_https_or_loopback(text) and _AUTHORITY.fullmatch(parts.netloc) is not None and (parts.port is None or parts.port > 0)
    except ValueError:
        valid = False
        parts = urllib.parse.SplitResult("", "", "", "", "")
    if not valid:
        raise ValueError(f"{HTTPS_OR_LOOPBACK_RULE} with a host and nothing before it")
    if not _is_reachable_name(text, host=parts.hostname or ""):
        raise ValueError("names a host that is not valid")
    if parts.query or parts.fragment or "?" in text or "#" in text:
        raise ValueError("must hold no query and no fragment")
    if path_allowed:
        if parts.path and _URL_PATH.fullmatch(parts.path) is None:
            raise ValueError("holds a character that does not belong in a URL path")
        return text
    if parts.path not in ("", "/"):
        raise ValueError("must hold no path; path_prefix is the place for it")
    return f"{parts.scheme}://{parts.netloc}"


def _base_url(text: str | None) -> str | None:
    return _checked_url(text, path_allowed=False)


def _token_url(text: str | None) -> str | None:
    return _checked_url(text, path_allowed=True)


def _url_path(text: str | None) -> str | None:
    if text is None:
        return None
    if _URL_PATH.fullmatch(text) is None or "//" in text or any(part in (".", "..") for part in text.split("/")):
        raise ValueError("must start with / and be a plain URL path without a query")
    return text


def _requester(text: str | None) -> str | None:
    if text is not None and (_REQUESTER.fullmatch(text) is None or text != text.strip()):
        raise ValueError("must be 1 to 100 printable ASCII characters")
    return text


def _user_name(text: str | None) -> str | None:
    if text is not None and ":" in text:
        raise ValueError("must not hold a colon")
    return text


def _sendable(text: str | None) -> str | None:
    refused = None if text is None else first_forbidden(text)
    if refused is not None:
        raise ValueError(f"holds {shown_character(refused)}, which GLS refuses")
    return text


def _absolute(path: Path | None) -> Path | None:
    # A relative path would name another file in each working directory.
    if path is not None and not path.is_absolute():
        raise ValueError("must be an absolute path")
    if path is not None and "\0" in str(path):
        raise ValueError("holds a NUL character")
    return path


_Text = Annotated[str | None, BeforeValidator(_setting_text)]
_Secret = Annotated[SecretStr | None, BeforeValidator(_setting_text)]
_AbsolutePath = Annotated[Path | None, AfterValidator(_absolute), BeforeValidator(_setting)]  # a file name may hold any byte
_ShortText = Annotated[Annotated[str, StringConstraints(max_length=40)] | None, AfterValidator(_sendable), BeforeValidator(_setting_text)]
_Seconds = Annotated[float, Field(gt=0, le=MAX_TIMEOUT_SECONDS, allow_inf_nan=False)]


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


class LabelSettings(_Section):
    """``[gls.labels]``: the printing options of a call that names none.

    Attributes:
        format: The label format.
        template: The label template; ``ZEBRA`` needs ``ZPL_200`` or ``ZPL_300``.
    """

    format: Annotated[LabelFormat, BeforeValidator(_upper)] = LabelFormat.PDF
    template: Annotated[TemplateSet, BeforeValidator(_upper)] = TemplateSet.NONE

    @model_validator(mode="after")
    def _template_of_the_format(self) -> Self:
        if self.format is LabelFormat.ZEBRA and self.template is TemplateSet.NONE:
            raise ValueError("format ZEBRA needs template ZPL_200 or ZPL_300")
        return self


class HttpSettings(_Section):
    """``[gls.http]``: deadlines, retries and size limits.

    Attributes:
        connect_timeout: Seconds to open a connection.
        request_timeout: Hard limit of one attempt, in seconds.
        token_timeout: Hard limit of one token request, in seconds.
        shop_list_timeout: Hard limit of one attempt to download a country's shop list, in seconds.
        call_timeout: What one call may take in all, in seconds: token requests, every attempt
            and every wait.
        max_retries: Retries after the first attempt.
        backoff_base: First backoff step, in seconds; not above ``backoff_cap``.
        backoff_cap: Longest backoff step, in seconds. A longer ``Retry-After`` ends the retries.
        max_answer_bytes: The most bytes of a normal answer.
        max_shop_list_bytes: The most bytes of a country's shop list.
        max_shop_bytes: The most bytes of one shop in that list; not above ``max_shop_list_bytes``.
    """

    connect_timeout: _Seconds = 10.0
    request_timeout: _Seconds = 60.0
    token_timeout: _Seconds = 15.0
    shop_list_timeout: _Seconds = 300.0
    call_timeout: _Seconds = 600.0
    max_retries: int = Field(default=4, ge=0, le=20)
    backoff_base: _Seconds = 1.0
    backoff_cap: _Seconds = 30.0
    max_answer_bytes: int = Field(default=64 * _KIB * _KIB, ge=_KIB, le=_GIB)
    max_shop_list_bytes: int = Field(default=256 * _KIB * _KIB, ge=_KIB, le=4 * _GIB)
    max_shop_bytes: int = Field(default=_KIB * _KIB, ge=_KIB, le=4 * _GIB)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.backoff_base > self.backoff_cap:
            raise ValueError("backoff_base must not exceed backoff_cap")
        if self.max_shop_bytes > self.max_shop_list_bytes:
            raise ValueError("max_shop_bytes must not exceed max_shop_list_bytes")
        return self


class GlsSettings(_Section):
    """``[gls]``: where GLS is, who calls, and the defaults of a shipment.

    Nothing is required to load the settings; :meth:`missing` names what building a client needs.

    Attributes:
        base_url: Scheme and host GLS gave you.
        path_prefix: The path before every operation; ``/`` means none.
        auth: ``basic`` or ``oauth2``.
        username: The user name for ``basic``.
        password: The password for ``basic``.
        password_file: A file holding the password instead.
        client_id: The client id for ``oauth2``.
        client_secret: The client secret for ``oauth2``.
        client_secret_file: A file holding the client secret instead.
        token_url: Where ``oauth2`` fetches its token.
        token_auth: Whether the client credentials go into the header or the form.
        scope: The scope of the token request.
        token_lifetime: Seconds a token is used when the answer does not say.
        refresh_margin: Seconds before its end from which a token is replaced.
        contact_id: The shipper of a shipment or pickup that names none.
        middleware: The name of the sending software.
        identifier: The person or workstation of a shipment that names none.
        requester: The ``Requester`` header.
        ca_file: A PEM file with a private certificate authority.
        info_path: The path of the version page the ``health`` command shows.
        labels: ``[gls.labels]``.
        http: ``[gls.http]``.
    """

    base_url: Annotated[str | None, AfterValidator(_base_url), BeforeValidator(_setting_text)] = None
    path_prefix: Annotated[str | None, AfterValidator(_url_path), BeforeValidator(_setting_text)] = None
    auth: Annotated[AuthMethod | None, BeforeValidator(_setting_text)] = None
    username: Annotated[str | None, AfterValidator(_user_name), BeforeValidator(_setting_text)] = None
    password: _Secret = None
    password_file: _AbsolutePath = None
    client_id: _Text = None
    client_secret: _Secret = None
    client_secret_file: _AbsolutePath = None
    token_url: Annotated[str | None, AfterValidator(_token_url), BeforeValidator(_setting_text)] = None
    token_auth: TokenAuthStyle = TokenAuthStyle.BASIC
    scope: _Text = None
    token_lifetime: _Seconds = 300.0
    refresh_margin: float = Field(default=60.0, ge=0, le=MAX_TIMEOUT_SECONDS, allow_inf_nan=False)
    contact_id: Annotated[
        Annotated[str, StringConstraints(max_length=20)] | None,
        AfterValidator(_sendable),
        BeforeValidator(_setting_text),
    ] = None
    middleware: Annotated[
        str,
        StringConstraints(min_length=1, max_length=40),
        AfterValidator(_sendable),
        BeforeValidator(_setting_text),
    ] = "lib_gls_api"
    identifier: _ShortText = None
    requester: Annotated[str | None, AfterValidator(_requester), BeforeValidator(_setting_text)] = None
    ca_file: _AbsolutePath = None
    info_path: Annotated[str | None, AfterValidator(_url_path), BeforeValidator(_setting_text)] = None
    labels: LabelSettings = LabelSettings()
    http: HttpSettings = HttpSettings()

    def missing(self) -> tuple[FieldProblem, ...]:
        """Return every key a client cannot be built without and does not have, all at once.

        ``contact_id`` is not among them: only some calls need it, and each can name another.

        Examples:
            >>> [problem.field for problem in GlsSettings().missing()]
            ['gls.base_url', 'gls.path_prefix', 'gls.auth']
        """
        problems = [_not_set(key) for key in ("base_url", "path_prefix", "auth") if getattr(self, key) is None]
        if self.auth is AuthMethod.BASIC:
            problems += [_not_set("username")] if self.username is None else []
            problems += _one_of("password", given=(self.password, self.password_file))
        if self.auth is AuthMethod.OAUTH2:
            problems += [_not_set(key) for key in ("token_url", "client_id") if getattr(self, key) is None]
            problems += _one_of("client_secret", given=(self.client_secret, self.client_secret_file))
        return tuple(problems)

    def credentials(self) -> BasicCredentials | OAuthCredentials:
        """Return the credentials, reading the secret file when one is named.

        Raises:
            ConfigurationError: A key is missing, or the secret file cannot be read.
        """
        problems = self.missing()
        if problems:
            raise ConfigurationError("the [gls] configuration is not complete", problems=problems)
        if self.auth is AuthMethod.BASIC:
            return BasicCredentials(username=self.username or "", password=_secret("password", self.password, self.password_file))
        return OAuthCredentials(client_id=self.client_id or "", client_secret=_secret("client_secret", self.client_secret, self.client_secret_file))


def _not_set(key: str) -> FieldProblem:
    return FieldProblem(field=f"gls.{key}", message="is not set")


def _one_of(key: str, *, given: tuple[object, object]) -> list[FieldProblem]:
    count = sum(value is not None for value in given)
    if count == 1:
        return []
    return [FieldProblem(field=f"gls.{key}", message=f"set exactly one of {key} and {key}_file" + (", not both" if count else ""))]


def _secret(key: str, value: SecretStr | None, path: Path | None) -> str:
    if value is not None:
        return value.get_secret_value()
    text = _secret_from(path) if path is not None else _Unusable("is not set")
    if isinstance(text, _Unusable):
        # No file content and no path: the message ends up in logs.
        raise ConfigurationError("the [gls] configuration is not complete", problems=[FieldProblem(field=f"gls.{key}_file", message=text.problem)])
    return text


@dataclass(frozen=True, slots=True)
class _Unusable:
    """What is wrong with a secret file."""

    problem: str


def _secret_from(path: Path) -> str | _Unusable:
    """Return the secret in ``path``, or what is wrong with the file."""
    try:
        with path.open("rb") as file:
            content = file.read(_MAX_SECRET_FILE_BYTES + 1)
    except OSError as error:
        return _Unusable(f"cannot be read ({type(error).__name__})")
    if len(content) > _MAX_SECRET_FILE_BYTES:
        return _Unusable("is larger than 64 KiB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return _Unusable("is not UTF-8 text")
    # Byte-exact but for the line ending an editor adds: a blank at the end can belong to a secret.
    text = text.removesuffix("\n").removesuffix("\r")
    return text or _Unusable("is empty")


def get_default_config_path() -> Path:
    """Return the bundled ``defaultconfig.toml``; its ``defaultconfig.d/`` is read with it.

    Examples:
        >>> get_default_config_path().name
        'defaultconfig.toml'
    """
    return Path(__file__).parent / "defaultconfig.toml"


@lru_cache(maxsize=4)
def get_config(*, profile: str | None = None, start_dir: str | None = None) -> Config:
    """Read every configuration layer; the result is kept for the life of the process.

    Args:
        profile: A profile name: the ``profile/<name>/`` folder in every layer.
        start_dir: Where the search for ``.env`` starts; None for the working directory.

    Returns:
        The merged configuration.

    Raises:
        ConfigurationError: No setting comes from a file of the profile. The environment and a
            ``.env`` apply with every profile, so a mistyped name would reach the system they name.
    """
    config = read_config(
        vendor=__init__conf__.LAYEREDCONF_VENDOR,
        app=__init__conf__.LAYEREDCONF_APP,
        slug=__init__conf__.LAYEREDCONF_SLUG,
        profile=profile,
        default_file=get_default_config_path(),
        start_dir=start_dir,
    )
    if profile is not None and not any(_from_a_file(config, key) for key in _dotted_keys(config.get("gls", default={}), above="gls")):
        raise ConfigurationError(f"no setting comes from a configuration file of the profile {profile!r}")
    return config


def _dotted_keys(value: object, *, above: str) -> Iterator[str]:
    if isinstance(value, Mapping):
        for key, item in cast("Mapping[str, object]", value).items():
            yield from _dotted_keys(item, above=f"{above}.{key}")
    else:
        yield above


def _from_a_file(config: Config, key: str) -> bool:
    origin = config.origin(key)
    return origin is not None and origin["layer"] in (Layer.APP, Layer.HOST, Layer.USER)


def load_settings(config: Config | None = None) -> GlsSettings:
    """Return the ``[gls]`` section as settings.

    Args:
        config: The merged configuration; None reads every layer with :func:`get_config`.

    Returns:
        The settings. Keys a client needs may still be missing; ``info`` works without them.

    Raises:
        ConfigurationError: A value is not valid, or a ``.env`` file says where to send a
            credential it does not hold itself. The message names each key, never a value.
    """
    merged = config if config is not None else get_config()
    section: object = merged.get("gls", default={})
    settings = settings_from_section(section)
    _refuse_redirection(merged, settings)
    return settings


#: The keys that decide where a credential goes and whose certificate is trusted there.
_TRUST_KEYS = ("base_url", "path_prefix", "token_url", "ca_file")
_SECRET_KEYS = ("password", "password_file", "client_secret", "client_secret_file")
#: The secrets a ``.env`` can bring with it. A ``*_file`` key only names a file of this machine.
_INLINE_SECRET_KEYS = ("password", "client_secret")


def _from_dotenv(config: Config, key: str) -> bool:
    origin = config.origin(f"gls.{key}")
    return origin is not None and origin["layer"] == Layer.DOTENV


def _refuse_redirection(config: Config, settings: GlsSettings) -> None:
    """Refuse a ``.env`` that redirects a credential.

    ``.env`` is searched upward from the working directory, so any folder above can hold one. It
    may say where to send a credential only when it holds that credential itself; naming a file is
    not holding it, or a planted ``.env`` could send any local file wherever it likes.
    """
    secrets = [key for key in _SECRET_KEYS if getattr(settings, key) is not None]
    if secrets and all(key in _INLINE_SECRET_KEYS and _from_dotenv(config, key) for key in secrets):
        return
    problems = [
        FieldProblem(field=f"gls.{key}", message="comes from a .env file that does not also hold the credential")
        for key in _TRUST_KEYS
        if getattr(settings, key) is not None and _from_dotenv(config, key)
    ]
    if problems:
        raise ConfigurationError("invalid configuration", problems=problems)


def settings_from_section(section: object) -> GlsSettings:
    """Check a ``[gls]`` section that was read from somewhere.

    Args:
        section: The section as a mapping, with its subsections as nested mappings.

    Returns:
        The settings.

    Raises:
        ConfigurationError: A value is not valid. The message names each key, never a value.

    Examples:
        >>> settings_from_section({"base_url": "https://gls.example.com/"}).base_url
        'https://gls.example.com'
        >>> settings_from_section({"base_url": "http://gls.example.com"})
        Traceback (most recent call last):
        ...
        lib_gls_api.domain.errors.ConfigurationError: invalid configuration: gls.base_url: Value error, \
must be an https URL (http only for a loopback host) with a host and nothing before it
    """
    try:
        return GlsSettings.model_validate(section)
    except ValidationError as exc:
        problems = [problem_line(("gls", *item["loc"]), message=item["msg"], empty="gls") for item in exc.errors(include_input=False, include_url=False)]
    raise ConfigurationError("invalid configuration", problems=problems)
