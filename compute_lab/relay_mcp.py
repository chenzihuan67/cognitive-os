"""Read-only local status tool for the isolated Antigravity workspace."""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .mcp_server import app
from .relay import CHECKS, OUTCOMES


@app.tool()
def test_status() -> dict:
    """Read the most recent fixed local test result. Never dispatch or edit tasks."""
    path = Path(sys.argv[2])
    if not path.is_file():
        return {"status": "empty"}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT seq, report FROM jobs ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        if not row or not row[1]:
            return {"status": "no_result"}
        data = json.loads(row[1])
        return {
            "seq": int(row[0]),
            "checks": {k: data[k] for k in CHECKS["accept"] if data.get(k) in OUTCOMES},
        }
    except (sqlite3.Error, ValueError, TypeError, AttributeError):
        return {"status": "unavailable"}


if __name__ == "__main__":
    app.run(transport="stdio")
