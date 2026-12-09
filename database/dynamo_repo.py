"""Storage functions backed by Amazon DynamoDB (used on AWS Lambda).

Same functions, same inputs and outputs as database/sql_repo.py.

Tables (names start with DDB_TABLE_PREFIX, default "qa_"):
  users       PK username                      -> login / unique usernames
  projects    PK user_id, SK id                -> a user's projects
  sessions    PK id          GSI user_id+created_at  -> open a chat / list chats
  analyses    PK user_id, SK sk (created_at#id) GSI session_id -> History / view
  tickets     PK user_id, SK sk (created_at#id) -> My Tickets

DynamoDB rules handled here:
  * no float type -> confidence is stored as Decimal and turned back into float
  * nested JSON (final_output, messages, tech_stack) is stored as a JSON string
  * provisioned capacity (small numbers) so it stays inside the always-free tier
"""
import json
import os
import uuid
from datetime import datetime
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

__all__ = ["setup", "create_tables",
           "get_user_by_username", "create_user", "update_password",
           "create_project", "list_projects", "get_project", "delete_project",
           "create_session", "get_session", "update_session", "list_sessions",
           "save_analysis", "list_analyses", "get_analysis_by_session",
           "save_ticket", "list_tickets"]

PREFIX = os.getenv("DDB_TABLE_PREFIX", "qa_")
REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "ap-south-1"))

_db = None


def _dynamodb():
    global _db
    if _db is None:
        _db = boto3.resource("dynamodb", region_name=REGION)
    return _db


def _t(name):
    return _dynamodb().Table(PREFIX + name)


def _now():
    return datetime.utcnow().isoformat() + "Z"


def _to_dec(x):
    return None if x is None else Decimal(str(x))


def _to_float(x):
    return None if x is None else float(x)


# ------------------------------------------------------------ table design
# Used by scripts/create_dynamo_tables.py and by the tests. The SAM template
# in Step 4 creates the same tables on AWS.
def _cap(r, w):
    return {"ReadCapacityUnits": r, "WriteCapacityUnits": w}


TABLES = {
    "users": dict(
        KeySchema=[{"AttributeName": "username", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "username", "AttributeType": "S"}],
        ProvisionedThroughput=_cap(2, 2)),
    "projects": dict(
        KeySchema=[{"AttributeName": "user_id", "KeyType": "HASH"},
                   {"AttributeName": "id", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "user_id", "AttributeType": "S"},
                              {"AttributeName": "id", "AttributeType": "S"}],
        ProvisionedThroughput=_cap(1, 1)),
    "sessions": dict(
        KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"},
                              {"AttributeName": "user_id", "AttributeType": "S"},
                              {"AttributeName": "created_at", "AttributeType": "S"}],
        GlobalSecondaryIndexes=[{
            "IndexName": "by_user",
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"},
                          {"AttributeName": "created_at", "KeyType": "RANGE"}],
            "Projection": {"ProjectionType": "KEYS_ONLY"},
            "ProvisionedThroughput": _cap(1, 1)}],
        ProvisionedThroughput=_cap(4, 4)),
    "analyses": dict(
        KeySchema=[{"AttributeName": "user_id", "KeyType": "HASH"},
                   {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "user_id", "AttributeType": "S"},
                              {"AttributeName": "sk", "AttributeType": "S"},
                              {"AttributeName": "session_id", "AttributeType": "S"}],
        GlobalSecondaryIndexes=[{
            "IndexName": "by_session",
            "KeySchema": [{"AttributeName": "session_id", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "KEYS_ONLY"},
            "ProvisionedThroughput": _cap(1, 1)}],
        ProvisionedThroughput=_cap(4, 4)),
    "tickets": dict(
        KeySchema=[{"AttributeName": "user_id", "KeyType": "HASH"},
                   {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "user_id", "AttributeType": "S"},
                              {"AttributeName": "sk", "AttributeType": "S"}],
        ProvisionedThroughput=_cap(1, 1)),
}
# Total: 13 RCU / 13 WCU (tables + indexes) - under the free 25 / 25.


def create_tables():
    """Create any missing tables and wait until they are ready."""
    client = _dynamodb().meta.client
    existing = set(client.list_tables()["TableNames"])
    for name, spec in TABLES.items():
        if PREFIX + name in existing:
            print(f"  exists : {PREFIX + name}")
            continue
        client.create_table(TableName=PREFIX + name, **spec)
        client.get_waiter("table_exists").wait(TableName=PREFIX + name)
        print(f"  created: {PREFIX + name}")


def setup():
    """At startup only check the tables are reachable (Lambda never creates them)."""
    _t("users").load()
    print(f"✓ DynamoDB ready ({PREFIX}* in {REGION})")


# ------------------------------------------------------------------- users
def get_user_by_username(username: str):
    item = _t("users").get_item(Key={"username": username}).get("Item")
    return {"id": item["id"], "username": item["username"],
            "password": item["password"]} if item else None


def create_user(username: str, password_hash: str) -> bool:
    """Returns False if the username is already taken."""
    try:
        _t("users").put_item(
            Item={"username": username, "id": str(uuid.uuid4()),
                  "password": password_hash, "created_at": _now()},
            ConditionExpression="attribute_not_exists(username)")
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def update_password(username: str, password_hash: str):
    _t("users").update_item(Key={"username": username},
                            UpdateExpression="SET password = :p",
                            ExpressionAttributeValues={":p": password_hash})


# ---------------------------------------------------------------- projects
def _project(i):
    return {"id": i["id"], "name": i.get("name"), "description": i.get("description"),
            "tech_stack": json.loads(i.get("tech_stack") or "{}"),
            "test_framework": i.get("test_framework"), "language": i.get("language"),
            "jira_project_key": i.get("jira_project_key"),
            "user_id": i["user_id"], "created_at": i.get("created_at")}


def create_project(user_id: str, data: dict) -> dict:
    item = {"user_id": user_id, "id": str(uuid.uuid4()), "created_at": _now(),
            **{k: v for k, v in data.items() if k != "tech_stack"},
            "tech_stack": json.dumps(data.get("tech_stack") or {})}
    _t("projects").put_item(Item=item)
    return _project(item)


def list_projects(user_id: str) -> list:
    items = _t("projects").query(KeyConditionExpression=Key("user_id").eq(user_id))["Items"]
    items.sort(key=lambda i: i.get("created_at", ""), reverse=True)
    return [_project(i) for i in items]


def get_project(project_id: str, user_id: str):
    """None unless the project exists AND belongs to this user."""
    if not project_id or not user_id:
        return None
    item = _t("projects").get_item(Key={"user_id": user_id, "id": project_id}).get("Item")
    return _project(item) if item else None


def delete_project(project_id: str, user_id: str) -> bool:
    try:
        _t("projects").delete_item(Key={"user_id": user_id, "id": project_id},
                                   ConditionExpression="attribute_exists(id)")
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


# ------------------------------------------------------ conversation sessions
def _session(i):
    return {"id": i["id"], "user_id": i["user_id"], "project_id": i.get("project_id"),
            "initial_logs": i.get("initial_logs"),
            "initial_description": i.get("initial_description"),
            "initial_code": i.get("initial_code"), "classification": i.get("classification"),
            "framework": i.get("framework"), "messages": json.loads(i.get("messages") or "[]"),
            "is_resolved": bool(i.get("is_resolved", False)),
            "created_at": i.get("created_at"), "updated_at": i.get("updated_at")}


def create_session(user_id: str, project_id, logs: str, description: str, code: str,
                   classification: str, framework: str, messages: list) -> str:
    sid, now = str(uuid.uuid4()), _now()
    _t("sessions").put_item(Item={
        "id": sid, "user_id": user_id, "project_id": project_id,
        "initial_logs": logs, "initial_description": description, "initial_code": code,
        "classification": classification, "framework": framework,
        "messages": json.dumps(messages), "is_resolved": False,
        "created_at": now, "updated_at": now})
    return sid


def get_session(session_id: str, user_id: str = None):
    """None if missing, or if user_id is given and the session is someone else's."""
    item = _t("sessions").get_item(Key={"id": session_id}).get("Item")
    if not item or (user_id is not None and item["user_id"] != user_id):
        return None
    return _session(item)


def update_session(session_id: str, messages: list = None, is_resolved: bool = None):
    sets, values = ["updated_at = :u"], {":u": _now()}
    if messages is not None:
        sets.append("messages = :m")
        values[":m"] = json.dumps(messages)
    if is_resolved is not None:
        sets.append("is_resolved = :r")
        values[":r"] = is_resolved
    _t("sessions").update_item(Key={"id": session_id},
                               UpdateExpression="SET " + ", ".join(sets),
                               ExpressionAttributeValues=values)


def list_sessions(user_id: str, limit: int = 20) -> list:
    keys = _t("sessions").query(IndexName="by_user",
                                KeyConditionExpression=Key("user_id").eq(user_id),
                                ScanIndexForward=False, Limit=limit)["Items"]
    if not keys:
        return []
    got = _dynamodb().batch_get_item(RequestItems={
        PREFIX + "sessions": {"Keys": [{"id": k["id"]} for k in keys]}})
    items = got["Responses"][PREFIX + "sessions"]
    items.sort(key=lambda i: i["created_at"], reverse=True)
    return [_session(i) for i in items]


# ---------------------------------------------------------- analysis history
def _analysis(i):
    return {"id": i["id"], "user_id": i["user_id"], "project_id": i.get("project_id"),
            "session_id": i.get("session_id"), "testcase_logs": i.get("testcase_logs"),
            "testcase_description": i.get("testcase_description"),
            "testcase_code": i.get("testcase_code"),
            "classification": i.get("classification"),
            "classification_confidence": _to_float(i.get("classification_confidence")),
            "analysis_type": i.get("analysis_type"), "framework": i.get("framework"),
            "final_output": json.loads(i.get("final_output") or "{}"),
            "channel_alert": i.get("channel_alert"), "created_at": i.get("created_at")}


def save_analysis(record: dict) -> str:
    aid, now = str(uuid.uuid4()), _now()
    item = {**record, "id": aid, "created_at": now, "sk": f"{now}#{aid}",
            "classification_confidence": _to_dec(record.get("classification_confidence")),
            "final_output": json.dumps(record.get("final_output") or {})}
    if not item.get("session_id"):          # index keys can't be empty
        item.pop("session_id", None)
    _t("analyses").put_item(Item=item)
    return aid


def list_analyses(user_id: str, limit: int = 20) -> list:
    items = _t("analyses").query(KeyConditionExpression=Key("user_id").eq(user_id),
                                 ScanIndexForward=False, Limit=limit)["Items"]
    return [_analysis(i) for i in items]


def get_analysis_by_session(session_id: str, user_id: str):
    keys = _t("analyses").query(IndexName="by_session",
                                KeyConditionExpression=Key("session_id").eq(session_id)
                                )["Items"]
    for k in keys:
        if k["user_id"] == user_id:
            item = _t("analyses").get_item(Key={"user_id": k["user_id"], "sk": k["sk"]})
            return _analysis(item["Item"]) if "Item" in item else None
    return None


# ------------------------------------------------------------- jira tickets
def save_ticket(user_id: str, ticket_key: str, ticket_url: str, summary: str,
                priority: str, is_demo: bool) -> str:
    tid, now = str(uuid.uuid4()), _now()
    _t("tickets").put_item(Item={
        "user_id": user_id, "sk": f"{now}#{tid}", "id": tid, "ticket_key": ticket_key,
        "ticket_url": ticket_url, "summary": summary, "priority": priority,
        "is_demo": bool(is_demo), "created_at": now})
    return tid


def list_tickets(user_id: str, limit: int = 50) -> list:
    items = _t("tickets").query(KeyConditionExpression=Key("user_id").eq(user_id),
                                ScanIndexForward=False, Limit=limit)["Items"]
    return [{"id": i["id"], "ticket_key": i.get("ticket_key"),
             "ticket_url": i.get("ticket_url"), "summary": i.get("summary"),
             "priority": i.get("priority"), "is_demo": bool(i.get("is_demo")),
             "created_at": i.get("created_at")} for i in items]