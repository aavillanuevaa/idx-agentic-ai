#!/usr/bin/env python3
"""Look up recent sold comps for a city from california_sold.

Usage:
    venv\\Scripts\\python.exe sold_comps.py "<city>" [months]

Prints a JSON array of up to 50 rows. Requires mysql-connector-python
(venv) — run with the venv's python.exe.
"""
import json
import sys

from db import get_sold_comps


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "usage: sold_comps.py \"<city>\" [months]"}))
        sys.exit(1)

    city = sys.argv[1]
    months = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    print(json.dumps(get_sold_comps(city, months), default=str))


if __name__ == "__main__":
    main()
