"""Every storage function, run twice: on SQLite (sql_repo) and on a fake
DynamoDB (dynamo_repo + moto). Both backends must behave the same.
No AWS account or network needed."""
import os
import tempfile
import time

import pytest

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test_repo.db"
# fake credentials so boto3 never touches a real AWS account
os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing",
                  AWS_DEFAULT_REGION="ap-south-1", AWS_REGION="ap-south-1")

from moto import mock_aws  # noqa: E402

from database import dynamo_repo, sql_repo  # noqa: E402


@pytest.fixture(params=["sql", "dynamodb"])
def repo(request):
    if request.param == "sql":
        sql_repo.setup()
        yield sql_repo
    else:
        with mock_aws():
            dynamo_repo._db = None          # new fake DynamoDB for each test
            dynamo_repo.create_tables()
            dynamo_repo.setup()
            yield dynamo_repo
            dynamo_repo._db = None


def test_users(repo):
    assert repo.create_user("alice", "hash1") is True
    assert repo.create_user("alice", "hash2") is False          # username taken
    u = repo.get_user_by_username("alice")
    assert u["username"] == "alice" and u["password"] == "hash1" and u["id"]
    repo.update_password("alice", "hash3")
    assert repo.get_user_by_username("alice")["password"] == "hash3"
    assert repo.get_user_by_username("nobody") is None


def test_projects_belong_to_their_owner(repo):
    p = repo.create_project("u1", {"name": "Shop", "description": "d",
                                   "tech_stack": {"backend": "FastAPI"},
                                   "test_framework": "pytest", "language": "python",
                                   "jira_project_key": "QA"})
    assert repo.get_project(p["id"], "u1")["tech_stack"] == {"backend": "FastAPI"}
    assert repo.get_project(p["id"], "someone-else") is None
    assert [x["id"] for x in repo.list_projects("u1")] == [p["id"]]
    assert repo.delete_project(p["id"], "someone-else") is False
    assert repo.delete_project(p["id"], "u1") is True
    assert repo.list_projects("u1") == []


def test_sessions(repo):
    first = [{"role": "assistant", "content": "{}", "timestamp": "t"}]
    sid = repo.create_session("u1", None, "logs", "desc", "code", "bug", "pytest", first)
    s = repo.get_session(sid)
    assert s["messages"] == first and s["is_resolved"] is False
    assert s["created_at"].endswith("Z")
    assert repo.get_session(sid, "u1") is not None
    assert repo.get_session(sid, "someone-else") is None

    more = first + [{"role": "user", "content": "why?", "timestamp": "t2"}]
    repo.update_session(sid, messages=more, is_resolved=True)
    s = repo.get_session(sid)
    assert len(s["messages"]) == 2 and s["is_resolved"] is True

    time.sleep(0.01)
    sid2 = repo.create_session("u1", None, "l", "d", "c", "bug", "pytest", first)
    assert [x["id"] for x in repo.list_sessions("u1")][:2] == [sid2, sid]   # newest first
    assert repo.list_sessions("someone-else") == []


def test_analysis_history(repo):
    rec = {"user_id": "u2", "project_id": None, "session_id": "s-1",
           "testcase_logs": "AssertionError", "testcase_description": "d",
           "testcase_code": "c", "classification": "bug",
           "classification_confidence": 0.87, "analysis_type": "backend",
           "framework": "pytest", "final_output": {"severity": "high"},
           "channel_alert": None}
    repo.save_analysis(rec)
    rows = repo.list_analyses("u2")
    assert len(rows) == 1 and rows[0]["final_output"]["severity"] == "high"
    got = repo.get_analysis_by_session("s-1", "u2")
    assert abs(got["classification_confidence"] - 0.87) < 1e-9
    assert repo.get_analysis_by_session("s-1", "someone-else") is None


def test_tickets(repo):
    repo.save_ticket("u3", "QA-1", "https://x/QA-1", "Login fails", "High", False)
    time.sleep(0.01)
    repo.save_ticket("u3", "DEMO-AB12C", "", "Cart total", "Medium", True)
    keys = [t["ticket_key"] for t in repo.list_tickets("u3")]
    assert keys == ["DEMO-AB12C", "QA-1"]                       # newest first
    assert repo.list_tickets("u3")[0]["is_demo"] is True