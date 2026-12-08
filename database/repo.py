"""The ONLY module the app uses to read/write data.

DB_BACKEND=sql       -> database/sql_repo.py    (SQLite locally and in CI; default)
DB_BACKEND=dynamodb  -> database/dynamo_repo.py (AWS)

Both files offer the same functions, so routes and agents never change.
"""
import os

from dotenv import load_dotenv

load_dotenv()

BACKEND = os.getenv("DB_BACKEND", "sql").lower()

if BACKEND == "sql":
    from database.sql_repo import *          # noqa: F401,F403
elif BACKEND == "dynamodb":
    from database.dynamo_repo import *       # noqa: F401,F403
else:
    raise ValueError(f"DB_BACKEND must be 'sql' or 'dynamodb', got {BACKEND!r}")