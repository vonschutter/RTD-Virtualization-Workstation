"""Route terminal arguments to the CLI so headless operations need no display."""

import sys

if len(sys.argv) > 1:
    from .cli import main
else:
    from .desktop import main
sys.exit(main())
