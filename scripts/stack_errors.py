"""Why did the CloudFormation deploy fail? Prints the stack status and every
*_FAILED event with its reason (newest first).

    python scripts/stack_errors.py              # stack "qa-assistant"
    python scripts/stack_errors.py other-name
"""
import sys

import boto3
from botocore.exceptions import ClientError

STACK = sys.argv[1] if len(sys.argv) > 1 else "qa-assistant"
cfn = boto3.client("cloudformation", region_name="ap-southeast-2")

try:
    stack = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    print(f"Stack {STACK}: {stack['StackStatus']}")
    if stack.get("StackStatusReason"):
        print("Reason:", stack["StackStatusReason"])
except ClientError as e:
    print(f"Stack {STACK}: not found ({e.response['Error']['Message']})")
    sys.exit()

print("\nFailed events (newest first):")
pages = cfn.get_paginator("describe_stack_events").paginate(StackName=STACK)
n = 0
for page in pages:
    for ev in page["StackEvents"]:
        if ev["ResourceStatus"].endswith("FAILED"):
            n += 1
            print(f"- {ev['Timestamp']:%H:%M:%S}  {ev['LogicalResourceId']}  {ev['ResourceStatus']}")
            print(f"    {ev.get('ResourceStatusReason', '')}")
if not n:
    print("(none)")