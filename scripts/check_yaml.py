"""Parse-check YAML files, because the packaged hook cannot run on this machine.

`check-yaml` from pre-commit-hooks does the same job and is the obvious choice.
It cannot run here: Windows Smart App Control blocks the `.exe` launcher that
pre-commit generates for it inside its cached virtualenv, with

    [WinError 4551] An Application Control policy has blocked this file

and the policy is enforcing, so it is not negotiable and must not be turned off.
The block is specific to that one generated launcher - `check-toml`, from the
same cached environment, runs fine - so this is not a broken environment and
reinstalling does not help. The Makefile already records the same workaround for
ruff and mypy: reach the code through `python -m` rather than through a
generated launcher.

The alternative was committing with `--no-verify`, which would have left every
YAML file in the repository unchecked from then on in exchange for one commit.
A validated workflow file matters more here than usual, because a malformed one
does not fail loudly - GitHub simply never runs it, and the dashboard it was
meant to refresh goes stale in silence.

`safe_load_all`, not `safe_load`, so a multi-document file is accepted rather
than reported as broken. `safe_` either way: this parses untrusted-by-default
input and must never construct arbitrary Python objects.
"""

import sys
from pathlib import Path

import yaml


def main(argv: list[str]) -> int:
    failures = 0
    for name in argv:
        path = Path(name)
        try:
            # list() forces the generator; safe_load_all is lazy and would
            # otherwise report nothing at all for a file that fails to parse.
            list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
        except yaml.YAMLError as error:
            print(f"{path}: {error}", file=sys.stderr)
            failures += 1
        except OSError as error:
            print(f"{path}: could not be read: {error}", file=sys.stderr)
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
