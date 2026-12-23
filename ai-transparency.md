# AI transparency

The author and owner of this project is the human, [@bitranox](https://github.com/bitranox).
They answer for everything published here. An AI assistant (Claude, run through the Claude Code
CLI) wrote this library under that direction. This page says where, plainly, so you can weigh the
work on its merits. The reasoning behind working this way is in [ai-stance.md](ai-stance.md).

## Who did what

The owner set the goal and the requirements: a typed, convenient client for everything the GLS
ShipIT API offers, including the data for label printing, to be built without stopping for
approval of each design choice. The AI read GLS's documentation, made the design choices,
wrote the code, the tests and these pages.

We have read and tested everything published here, and the owner has read the code. The next
section says what those tests cover and what they do not.

## What has been checked, and what has not

`make test` runs Ruff, Pyright in strict mode, the import-linter layer contracts, Bandit,
pip-audit and Pytest, and `make test-all` runs the tests on every supported Python version.
The tests talk to a fake GLS server on the local machine.

**The library has not yet been run against a GLS system.** Field names and behaviour come from
GLS's documentation, which does not agree with itself in every place. Try it on a test system
before you rely on it. The live tests in `tests/test_live.py` do that.

## Checking it yourself

Read `src/lib_gls_api/`; the layers are described in
[docs/systemdesign/module_reference.md](docs/systemdesign/module_reference.md). Run `make test`.
If something does not line up, open an issue.

## License and attribution

The text and code here are under the MIT License (see [LICENSE](LICENSE)). Anthropic's terms put
ownership of model output with the user, so the human owns this and answers for it.
