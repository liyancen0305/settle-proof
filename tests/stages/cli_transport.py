"""Only this test process injects the S07 contract double."""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path.cwd()))
from test_s07_grok import ENV, Config, provider  # noqa: E402

from acme.application.service import compose  # noqa: E402
from acme.entrypoints.cli import main  # noqa: E402


def factory(settings):
    return compose(
        settings, live_config=Config(env=ENV), transport=httpx.MockTransport(provider(calls))
    )


if __name__ == "__main__":
    calls = []
    status = main(sys.argv[1:], factory=factory)
    print(len(calls), file=sys.stderr)
    raise SystemExit(status)
