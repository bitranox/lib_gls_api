# Installation

Python 3.11 or newer.

```bash
uv add lib_gls_api                                  # into a project
uv tool install lib_gls_api                         # the command lib-gls-api, on its own
uvx lib_gls_api info                                # run once without installing
pip install lib_gls_api                             # without uv
uv add "lib_gls_api @ git+https://github.com/bitranox/lib_gls_api"   # the latest sources
```

The package installs two equal commands, `lib-gls-api` and `lib_gls_api`; `python -m lib_gls_api`
works too.

Then set it up: [configuration.md](configuration.md).
