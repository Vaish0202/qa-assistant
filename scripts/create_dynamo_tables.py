"""Create the QA Assistant tables in YOUR AWS account (run once).

    python scripts/create_dynamo_tables.py

Uses the credentials from `aws configure` and the region in AWS_REGION
(default ap-south-1). Safe to run again: existing tables are skipped.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from database import dynamo_repo  # noqa: E402

print(f"Region: {dynamo_repo.REGION}   prefix: {dynamo_repo.PREFIX}")
dynamo_repo.create_tables()
dynamo_repo.setup()