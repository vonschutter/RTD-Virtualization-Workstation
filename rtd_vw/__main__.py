#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  __main__.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Route terminal arguments to the CLI so headless operations need no display.
#:: Value:        Keep headless CLI operations independent of GTK startup.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Route terminal arguments to the CLI so headless operations need no display."""

import sys

if len(sys.argv) > 1:
    from .cli import main
else:
    from .desktop import main
sys.exit(main())
