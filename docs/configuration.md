# Configuration

The settings are the `[gls]` section of a layered configuration
([lib_layered_config](https://github.com/bitranox/lib_layered_config)). Later layers win:
bundled defaults, application, host and user configuration files, a `.env` file, the environment.

| Where       | How a key is written                                     |
|-------------|----------------------------------------------------------|
| config file | `[gls]` then `base_url = "..."`; subsection `[gls.http]` |
| `.env`      | `GLS__BASE_URL=...`, `GLS__HTTP__MAX_RETRIES=...`        |
| environment | `LIB_GLS_API___GLS__BASE_URL=...`                        |

The bundled file
[defaultconfig.d/20-gls.toml](../src/lib_gls_api/defaultconfig.d/20-gls.toml) describes every
key, its default and its limits. For a key whose default is empty, an
empty string means "not set"; every other key refuses it.

## Where the files go

| File        | Linux                                                                   | macOS                                                            | Windows                                           |
|-------------|-------------------------------------------------------------------------|------------------------------------------------------------------|---------------------------------------------------|
| application | `/etc/xdg/lib_gls_api/config.toml`, then `/etc/lib_gls_api/config.toml` | `/Library/Application Support/bitranox/lib_gls_api/config.toml`  | `%ProgramData%\bitranox\lib_gls_api\config.toml`  |
| host        | `hosts/<hostname>.toml` in either application folder                    | `hosts/<hostname>.toml` in the application folder                | `hosts\<hostname>.toml` in the application folder |
| user        | `~/.config/lib_gls_api/config.toml`                                     | `~/Library/Application Support/bitranox/lib_gls_api/config.toml` | `%APPDATA%\bitranox\lib_gls_api\config.toml`      |

On Linux both application files are read, and `/etc/lib_gls_api` wins; `$XDG_CONFIG_HOME`, when set,
stands for `~/.config`.

`lib-gls-api --profile test ...` reads the files in the subfolder `profile/test/` of each of these
folders, such as `~/.config/lib_gls_api/profile/test/config.toml`, **instead of** the files above. The
bundled defaults, a `.env` found from the working directory and the environment apply as always.
A profile none of whose files sets a key that takes effect is refused, so that a mistyped name
does not reach the system the environment names.

## Required

| Key                                                               | Meaning                                                                                     |
|-------------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| `base_url`                                                        | scheme and host GLS gave you                                                                |
| `path_prefix`                                                     | path before every operation, `/` for none                                                   |
| `auth`                                                            | `basic` or `oauth2`                                                                         |
| `username`, `password` or `password_file`                         | for `basic`                                                                                 |
| `client_id`, `client_secret` or `client_secret_file`, `token_url` | for `oauth2`                                                                                |
| `contact_id`                                                      | needed to create or validate shipments and to order pickups; `missing()` does not report it |

A `*_file` key names a file that holds the secret and nothing else, by its absolute path. Prefer
it to an inline secret.

## The GLS sandbox

An app from the [GLS developer portal](https://dev-portal.gls-group.net) with the API "ShipIT-Farm"
uses these values for the sandbox:

```toml
[gls]
base_url = "https://api-sandbox.gls-group.net"
path_prefix = "/shipit-farm/v1/backend/rs"
auth = "oauth2"
token_url = "https://api-sandbox.gls-group.net/oauth2/v2/token"
```

The portal can show the API as enabled while every call is still refused with HTTP 401. GLS probably
still has to link the app to your ShipIT account: send your GLS contact the App ID and your customer
number, never the secret, and ask for the contact ID. Then run `lib-gls-api health`.

## The `.env` rule

`.env` is searched upward from the working directory, so a file planted in a folder you happen to
work in must not decide where your credentials go. `base_url`, `path_prefix`, `token_url` and
`ca_file` are read from a `.env` only when that `.env` also holds the secret itself (`password` or
`client_secret`, inline) that would be sent there. Otherwise building the settings fails. A
`password_file` or `client_secret_file` in `.env` does not count. A service should set the
destination in its environment or in a configuration file.

## Other rules

- Plain `http` is accepted only for a server on this machine.
- `http.max_retries` applies to requests that change nothing, and to what is certain to have changed
  nothing: a connection that could not be made, and the token request. A request that may have created
  or changed something is never sent again. Nothing is repeated once a request has used up its full
  time without a complete answer.
- When GLS says with `Retry-After` how long to wait, a retry waits at least that long. If that is more
  than `http.backoff_cap`, the error is raised at once and the wait is yours to decide.
- A request that changes something is sent only while more than half of `http.request_timeout` (or
  of `http.call_timeout`, when that is shorter) is left. Otherwise the call ends as `not_sent`.

## In code

```python
from lib_gls_api import create_client, load_settings

settings = load_settings()  # every layer
problems = settings.missing()  # every key a client cannot be built without; not contact_id
client = create_client(settings)
```

`GlsSettings` can also be built directly, for example
`GlsSettings.model_validate({"base_url": "https://shipit.example", ...})`.
