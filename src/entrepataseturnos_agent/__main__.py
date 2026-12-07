"""Container entry point: ``python -m entrepataseturnos_agent``."""

from __future__ import annotations

import sys

from entrepataseturnos_agent import lifecycle
from entrepataseturnos_agent.log import configure_logging


def main() -> None:
    # Start at INFO; lifecycle switches to LOG_LEVEL once settings are validated.
    configure_logging("INFO")
    sys.exit(lifecycle.run())


if __name__ == "__main__":
    main()
