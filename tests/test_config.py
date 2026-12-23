"""The ``[gls]`` configuration: layers, checks, secrets, and messages that hold no value."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

from lib_gls_api.config import GlsSettings, HttpSettings, LabelSettings, get_default_config_path, load_settings, settings_from_section
from lib_gls_api.domain.credentials import BasicCredentials, OAuthCredentials
from lib_gls_api.domain.enums import AuthMethod, LabelFormat, TemplateSet
from lib_gls_api.domain.errors import ConfigurationError, Outcome

pytestmark = pytest.mark.os_agnostic

MARK = "Mark3r"
BASIC: dict[str, Any] = {"base_url": "https://gls.example.com", "path_prefix": "/backend/rs", "auth": "basic", "username": "shop", "password": "pw"}
OAUTH: dict[str, Any] = {
    "base_url": "https://gls.example.com",
    "path_prefix": "/",
    "auth": "oauth2",
    "client_id": "shop",
    "client_secret": "cs",
    "token_url": "https://login.example.com/oauth2/token",
}


def test_the_bundled_defaults_are_the_models_defaults() -> None:
    bundled = tomllib.loads((get_default_config_path().parent / "defaultconfig.d" / "20-gls.toml").read_text(encoding="utf-8"))["gls"]
    assert settings_from_section(bundled) == GlsSettings()
    assert set(bundled) == set(GlsSettings.model_fields)
    assert set(bundled["http"]) == set(HttpSettings.model_fields)
    assert set(bundled["labels"]) == set(LabelSettings.model_fields)


def test_settings_load_without_any_configuration_and_name_every_missing_key() -> None:
    settings = load_settings()
    with pytest.raises(ConfigurationError) as caught:
        settings.credentials()
    assert [problem.field for problem in caught.value.problems] == ["gls.base_url", "gls.path_prefix", "gls.auth"]
    assert caught.value.outcome is Outcome.NOT_SENT


@pytest.mark.parametrize(
    ("section", "missing"),
    [
        ({"auth": "basic"}, ["gls.base_url", "gls.path_prefix", "gls.username", "gls.password"]),
        ({"auth": "oauth2"}, ["gls.base_url", "gls.path_prefix", "gls.token_url", "gls.client_id", "gls.client_secret"]),
        (BASIC | {"password_file": str(Path("/x").absolute())}, ["gls.password"]),
        (OAUTH | {"client_secret_file": str(Path("/x").absolute())}, ["gls.client_secret"]),
        (BASIC, []),
        (OAUTH, []),
    ],
    ids=["basic", "oauth", "two-passwords", "two-secrets", "basic-complete", "oauth-complete"],
)
def test_all_missing_keys_come_in_one_message(section: dict[str, Any], missing: list[str]) -> None:
    assert [problem.field for problem in settings_from_section(section).missing()] == missing


def test_credentials_of_both_methods() -> None:
    basic = settings_from_section(BASIC).credentials()
    oauth = settings_from_section(OAUTH).credentials()
    assert isinstance(basic, BasicCredentials)
    assert (basic.username, basic.password) == ("shop", "pw")
    assert isinstance(oauth, OAuthCredentials)
    assert (oauth.client_id, oauth.client_secret) == ("shop", "cs")


def test_dot_env_and_environment_reach_every_level(isolated_configuration: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (isolated_configuration / ".env").write_text("GLS__AUTH=basic\nGLS__CONTACT_ID=0012345678\nGLS__HTTP__MAX_RETRIES=7\n", encoding="utf-8")
    monkeypatch.setenv("LIB_GLS_API___GLS__HTTP__MAX_RETRIES", "9")
    monkeypatch.setenv("LIB_GLS_API___GLS__PASSWORD", "12345678")
    monkeypatch.setenv("LIB_GLS_API___GLS__LABELS__FORMAT", "png")
    settings = load_settings()
    assert settings.auth is AuthMethod.BASIC
    assert settings.contact_id == "0012345678"
    assert settings.http.max_retries == 9
    assert settings.password is not None
    assert settings.password.get_secret_value() == "12345678"
    assert settings.labels.format is LabelFormat.PNG


def test_a_secret_read_as_a_flag_is_refused_with_the_way_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIB_GLS_API___GLS__PASSWORD", "true")
    with pytest.raises(ConfigurationError, match=r"gls\.password: .*_file"):
        load_settings()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("base_url", f"http://{MARK}.example.com"),
        ("base_url", f"https://user:{MARK}@gls.example.com"),
        ("base_url", f"https://gls.example.com/{MARK}"),
        ("base_url", f"https://gls.example.com?{MARK}"),
        ("base_url", f"https://gls.example.com#{MARK}"),
        ("base_url", f"https://gls.example.com\\@{MARK}.example.com"),
        ("base_url", f"https://{MARK}.example.com:99999"),
        ("base_url", f"https://[{MARK}"),
        ("base_url", f"https://gls.example.com\n.{MARK}.example.com"),
        ("base_url", f"https://{MARK}..example.com"),
        ("base_url", f"https://{'x' * 64}.{MARK}.example.com"),
        ("base_url", "https://999.1.1.1"),
        ("token_url", f"https://{MARK}..example.com/token"),
        ("token_url", "https://999.1.1.1/token"),
        ("path_prefix", f"backend/{MARK}"),
        ("path_prefix", f"/backend/../{MARK}"),
        ("path_prefix", f"/backend?{MARK}"),
        ("path_prefix", f"//{MARK}"),
        ("auth", MARK),
        ("username", f"{MARK}:x"),
        ("password_file", f"relative/{MARK}"),
        ("client_secret_file", f"~/{MARK}"),
        ("token_url", f"http://{MARK}.example.com/token"),
        ("token_auth", MARK),
        ("contact_id", MARK * 4),
        ("contact_id", f"{MARK};1"),
        ("middleware", MARK * 7),
        ("middleware", ""),
        ("identifier", f"{MARK}\n"),
        ("requester", f"{MARK}\r\nX: y"),
        ("requester", MARK * 20),
        ("ca_file", f"{MARK}.pem"),
        ("info_path", f"{MARK}"),
        ("token_lifetime", 0),
        ("refresh_margin", -1),
        ("no_such_key", MARK),
        ("labels", {"format": MARK}),
        ("labels", {"format": "ZEBRA"}),
        ("http", {"request_timeout": 0}),
        ("http", {"request_timeout": "nan"}),
        ("http", {"request_timeout": "inf"}),
        ("http", {"call_timeout": 2147484}),
        ("http", {"max_retries": 21}),
        ("http", {"backoff_base": 40}),
        ("http", {"max_answer_bytes": 1}),
        ("http", {"max_shop_bytes": 2048, "max_shop_list_bytes": 1024}),
    ],
)
def test_an_invalid_value_is_refused_naming_the_key_not_the_value(key: str, value: object) -> None:
    with pytest.raises(ConfigurationError) as caught:
        settings_from_section({key: value})
    assert f"gls.{key}" in str(caught.value)
    assert MARK not in str(caught.value).replace("no_such_key", "")
    assert MARK not in repr(caught.value)
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


@pytest.mark.parametrize("url", ["https://gls.example.com:8443", "http://127.0.0.1:9000", "http://[::1]:9000", "http://localhost:9000"])
def test_a_base_url_may_end_with_a_slash(url: str) -> None:
    assert settings_from_section({"base_url": url + "/"}).base_url == url


def test_an_empty_string_means_not_set() -> None:
    settings = settings_from_section(dict.fromkeys(("base_url", "auth", "username", "password", "contact_id", "requester", "ca_file", "scope"), "  "))
    assert settings == GlsSettings()


def test_zebra_with_a_resolution_is_a_valid_default() -> None:
    assert settings_from_section({"labels": {"format": "zebra", "template": "zpl_300"}}).labels.template is TemplateSet.ZPL_300


def test_the_path_of_a_secret_file_may_hold_a_byte_that_is_no_utf_8() -> None:
    path = Path("/x").absolute() / f"caf{chr(0xDCE9)}"  # how Python reads such a name from the system
    assert settings_from_section(BASIC | {"password": "", "password_file": str(path)}).password_file == path


@pytest.mark.parametrize(
    ("content", "secret"),
    [
        (b"s3cret\n", "s3cret"),
        (b"s3cret\r\n", "s3cret"),
        (b"\xef\xbb\xbfs3cret", "s3cret"),
        (b" s3cret \n\n", " s3cret \n"),
        ("pässwörd".encode(), "pässwörd"),
        (b"a\rb", "a\rb"),
        (b"true", "true"),
    ],
)
def test_a_secret_file_is_read_byte_exact(tmp_path: Path, content: bytes, secret: str) -> None:
    file = tmp_path / "secret"
    file.write_bytes(content)
    credentials = settings_from_section(BASIC | {"password": "", "password_file": str(file)}).credentials()
    assert isinstance(credentials, BasicCredentials)
    assert credentials.password == secret


@pytest.mark.parametrize(
    ("content", "message"),
    [(None, "cannot be read"), (b"", "is empty"), (b"\n", "is empty"), (b"\xff\xfe" + MARK.encode(), "not UTF-8"), (b"x" * 65537, "larger than 64 KiB")],
    ids=["absent", "empty", "blank-line", "binary", "large"],
)
def test_an_unusable_secret_file_is_refused_without_its_path_or_content(tmp_path: Path, content: bytes | None, message: str) -> None:
    file = tmp_path / f"{MARK}-secret"
    if content is not None:
        file.write_bytes(content)
    settings = settings_from_section(OAUTH | {"client_secret": "", "client_secret_file": str(file)})
    with pytest.raises(ConfigurationError, match=message) as caught:
        settings.credentials()
    assert "gls.client_secret_file" in str(caught.value)
    assert MARK not in str(caught.value)
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


def test_settings_never_show_their_secrets() -> None:
    settings = settings_from_section(BASIC | {"password": MARK, "client_secret": MARK})
    assert MARK not in repr(settings)
    assert MARK not in str(settings)
    assert MARK not in json.dumps(settings.model_dump(mode="json"))
