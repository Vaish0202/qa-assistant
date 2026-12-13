"""One-time setup: let GitHub Actions (main branch of Vaish0202/qa-assistant)
log in to this AWS account with OIDC - no AWS keys stored in GitHub.

    python scripts/setup_github_oidc.py

Creates (or reuses) the GitHub OIDC identity provider and the role
github-deploy-qa-assistant, then prints the role ARN for the GitHub secret
AWS_DEPLOY_ROLE_ARN. Safe to run again.
"""
import json

import boto3
from botocore.exceptions import ClientError

REPO = "Vaish0202/qa-assistant"
BRANCH = "main"
ROLE_NAME = "github-deploy-qa-assistant"
HOST = "token.actions.githubusercontent.com"

iam = boto3.client("iam")
account = boto3.client("sts").get_caller_identity()["Account"]
provider_arn = f"arn:aws:iam::{account}:oidc-provider/{HOST}"

# 1) Identity provider: AWS trusts tokens issued by GitHub Actions
try:
    iam.create_open_id_connect_provider(
        Url=f"https://{HOST}",
        ClientIDList=["sts.amazonaws.com"],
        ThumbprintList=["6938fd4d98bab03faadb97b34396831e3780aea1"],
    )
    print("created  identity provider:", provider_arn)
except ClientError as e:
    if e.response["Error"]["Code"] != "EntityAlreadyExists":
        raise
    print("exists   identity provider:", provider_arn)

# 2) Role that ONLY workflows on the main branch of this repo can use
trust = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"Federated": provider_arn},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {
            f"{HOST}:aud": "sts.amazonaws.com",
                        
            f"{HOST}:sub": [
                f"repo:{REPO}:ref:refs/heads/{BRANCH}",
                f"repo:Vaish0202@134643670/qa-assistant@1329660278:ref:refs/heads/{BRANCH}",
            ],
        }},
    }],
}
try:
    role = iam.create_role(RoleName=ROLE_NAME,
                           AssumeRolePolicyDocument=json.dumps(trust),
                           Description=f"GitHub Actions deploy for {REPO} ({BRANCH})")
    print("created  role:", ROLE_NAME)
except ClientError as e:
    if e.response["Error"]["Code"] != "EntityAlreadyExists":
        raise
    iam.update_assume_role_policy(RoleName=ROLE_NAME, PolicyDocument=json.dumps(trust))
    role = iam.get_role(RoleName=ROLE_NAME)
    print("exists   role:", ROLE_NAME, "(trust policy refreshed)")

iam.attach_role_policy(RoleName=ROLE_NAME,
                       PolicyArn="arn:aws:iam::aws:policy/AdministratorAccess")

print("\nGitHub secret AWS_DEPLOY_ROLE_ARN =", role["Role"]["Arn"])