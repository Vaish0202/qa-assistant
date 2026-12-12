"""Which regions allow DynamoDB for this account? (uses boto3 + your aws configure keys)"""
import boto3
from botocore.exceptions import ClientError

regions = boto3.session.Session().get_available_regions("dynamodb")
first_error = None
for r in regions:
    try:
        boto3.client("dynamodb", region_name=r).list_tables(Limit=1)
        print(f"{r:16} ALLOWED")
    except ClientError as e:
        print(f"{r:16} denied ({e.response['Error']['Code']})")
        first_error = first_error or str(e)
    except Exception as e:                      # e.g. region not enabled for the account
        print(f"{r:16} error  ({type(e).__name__})")

print("\nFirst full error:\n", first_error)