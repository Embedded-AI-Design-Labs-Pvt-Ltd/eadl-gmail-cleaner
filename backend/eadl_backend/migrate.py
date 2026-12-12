"""Create the application schema. Connection details come from the environment."""

from __future__ import annotations

import os

from eadl_backend.db import init_db, make_engine


def main() -> None:
    url = os.environ.get("EADL_DATABASE_URL", "")
    if not url:
        raise SystemExit("Set EADL_DATABASE_URL. This command does not embed a database password.")
    engine = make_engine(url)
    init_db(engine)
    print("Schema is ready.")


if __name__ == "__main__":
    main()
