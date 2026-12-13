"""Why does GitHub's OIDC login to AWS fail? Prints the role trust policy, the
OIDC provider, and AWS's own log (CloudTrail) of recent login attempts.

    python scripts/debug_github_oidc.py
"""
import json
from datetime import datetime, timedelta, timezone

import boto3

ROLE_NAME = "github-deploy-qa-assistant"
HOST = "token.actions.githubusercontent.com"

iam = boto3.client("iam")
account = boto3.client("sts").get_caller_identity()["Account"]

print("=== 1. Role trust policy")
role = iam.get_role(RoleName=ROLE_NAME)["Role"]
print("ARN:", role["Arn"])
print(json.dumps(role["AssumeRolePolicyDocument"], indent=2))

print("\n=== 2. OIDC provider")
p = iam.get_open_id_connect_provider(
    OpenIDConnectProviderArn=f"arn:aws:iam::{account}:oidc-provider/{HOST}")
print("Url:", p.get("Url"), "| ClientIDs:", p.get("ClientIDList"),
      "| Thumbprints:", p.get("ThumbprintList"))

print("\n=== 3. Recent login attempts (CloudTrail, last 24 h)")
since = datetime.now(timezone.utc) - timedelta(hours=24)
found = False
for region in ("ap-southeast-2", "us-east-1"):
    try:
        events = boto3.client("cloudtrail", region_name=region).lookup_events(
            LookupAttributes=[{"AttributeKey": "EventName",
                               "AttributeValue": "AssumeRoleWithWebIdentity"}],
            StartTime=since, MaxResults=5)["Events"]
    except Exception as e:
        print(f"[{region}] could not read CloudTrail: {e}")
        continue
    for ev in events:
        found = True
        rec = json.loads(ev["CloudTrailEvent"])
        ui = rec.get("userIdentity", {})
        print(f"\n[{region}] {ev['EventTime']}")
        print("  errorCode   :", rec.get("errorCode"))
        print("  errorMessage:", rec.get("errorMessage"))
        print("  sent by     :", ui.get("identityProvider"))
        print("  GitHub sub  :", ui.get("userName"))
        print("  role asked  :", (rec.get("requestParameters") or {}).get("roleArn"))
if not found:
    print("No AssumeRoleWithWebIdentity events found yet (they can take ~5-15 min to appear).")