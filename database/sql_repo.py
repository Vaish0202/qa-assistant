"""Storage functions backed by SQLAlchemy (SQLite on your laptop and in CI).

Every function takes and returns plain dicts / strings - never ORM objects -
so database/dynamo_repo.py can offer exactly the same functions for AWS.
Times are returned as ISO strings in UTC ending in "Z".
"""
import uuid
from datetime import datetime

from sqlalchemy.exc import IntegrityError

from database.models import (AnalysisHistory, ConversationSession, JiraTicket,
                             Project, SessionLocal, User, init_db)

# The functions database/repo.py hands to the rest of the app.
__all__ = ["setup",
           "get_user_by_username", "create_user", "update_password",
           "create_project", "list_projects", "get_project", "delete_project",
           "create_session", "get_session", "update_session", "list_sessions",
           "save_analysis", "list_analyses", "get_analysis_by_session",
           "save_ticket", "list_tickets"]


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def setup():
    """Create the tables if they don't exist (called once at startup)."""
    init_db()


# ------------------------------------------------------------------- users
def get_user_by_username(username: str):
    with SessionLocal() as db:
        u = db.query(User).filter(User.username == username).first()
        return {"id": u.id, "username": u.username, "password": u.password} if u else None


def create_user(username: str, password_hash: str) -> bool:
    """Returns False if the username is already taken."""
    with SessionLocal() as db:
        if db.query(User.id).filter(User.username == username).first():
            return False
        db.add(User(id=str(uuid.uuid4()), username=username, password=password_hash))
        try:
            db.commit()
        except IntegrityError:          # two sign-ups with the same name at once
            return False
        return True


def update_password(username: str, password_hash: str):
    with SessionLocal() as db:
        db.query(User).filter(User.username == username).update({"password": password_hash})
        db.commit()


# ---------------------------------------------------------------- projects
def _project(p):
    return {"id": p.id, "name": p.name, "description": p.description,
            "tech_stack": p.tech_stack or {}, "test_framework": p.test_framework,
            "language": p.language, "jira_project_key": p.jira_project_key,
            "user_id": p.user_id, "created_at": _iso(p.created_at)}


def create_project(user_id: str, data: dict) -> dict:
    with SessionLocal() as db:
        p = Project(id=str(uuid.uuid4()), user_id=user_id, **data)
        db.add(p)
        db.commit()
        return _project(p)


def list_projects(user_id: str) -> list:
    with SessionLocal() as db:
        rows = db.query(Project).filter(Project.user_id == user_id)\
                 .order_by(Project.created_at.desc()).all()
        return [_project(p) for p in rows]


def get_project(project_id: str, user_id: str):
    """None unless the project exists AND belongs to this user."""
    with SessionLocal() as db:
        p = db.query(Project).filter(Project.id == project_id,
                                     Project.user_id == user_id).first()
        return _project(p) if p else None


def delete_project(project_id: str, user_id: str) -> bool:
    with SessionLocal() as db:
        n = db.query(Project).filter(Project.id == project_id,
                                     Project.user_id == user_id).delete()
        db.commit()
        return n > 0


# ------------------------------------------------------ conversation sessions
def _session(s):
    return {"id": s.id, "user_id": s.user_id, "project_id": s.project_id,
            "initial_logs": s.initial_logs, "initial_description": s.initial_description,
            "initial_code": s.initial_code, "classification": s.classification,
            "framework": s.framework, "messages": s.messages or [],
            "is_resolved": bool(s.is_resolved),
            "created_at": _iso(s.created_at), "updated_at": _iso(s.updated_at)}


def create_session(user_id: str, project_id, logs: str, description: str, code: str,
                   classification: str, framework: str, messages: list) -> str:
    with SessionLocal() as db:
        s = ConversationSession(id=str(uuid.uuid4()), user_id=user_id, project_id=project_id,
                                initial_logs=logs, initial_description=description,
                                initial_code=code, classification=classification,
                                framework=framework, messages=messages, is_resolved=False)
        db.add(s)
        db.commit()
        return s.id


def get_session(session_id: str, user_id: str = None):
    """None if missing, or if user_id is given and the session is someone else's."""
    with SessionLocal() as db:
        s = db.query(ConversationSession).filter(ConversationSession.id == session_id).first()
        if not s or (user_id is not None and s.user_id != user_id):
            return None
        return _session(s)


def update_session(session_id: str, messages: list = None, is_resolved: bool = None):
    changes = {"updated_at": datetime.utcnow()}
    if messages is not None:
        changes["messages"] = messages
    if is_resolved is not None:
        changes["is_resolved"] = is_resolved
    with SessionLocal() as db:
        db.query(ConversationSession).filter(ConversationSession.id == session_id)\
          .update(changes)
        db.commit()


def list_sessions(user_id: str, limit: int = 20) -> list:
    with SessionLocal() as db:
        rows = db.query(ConversationSession)\
                 .filter(ConversationSession.user_id == user_id)\
                 .order_by(ConversationSession.created_at.desc()).limit(limit).all()
        return [_session(s) for s in rows]


# ---------------------------------------------------------- analysis history
def _analysis(r):
    return {"id": r.id, "user_id": r.user_id, "project_id": r.project_id,
            "session_id": r.session_id, "testcase_logs": r.testcase_logs,
            "testcase_description": r.testcase_description,
            "testcase_code": r.testcase_code, "classification": r.classification,
            "classification_confidence": r.classification_confidence,
            "analysis_type": r.analysis_type, "framework": r.framework,
            "final_output": r.final_output or {}, "channel_alert": r.channel_alert,
            "created_at": _iso(r.created_at)}


def save_analysis(record: dict) -> str:
    """record keys = the AnalysisHistory columns (user_id, session_id, ...)."""
    with SessionLocal() as db:
        r = AnalysisHistory(id=str(uuid.uuid4()), **record)
        db.add(r)
        db.commit()
        return r.id


def list_analyses(user_id: str, limit: int = 20) -> list:
    with SessionLocal() as db:
        rows = db.query(AnalysisHistory).filter(AnalysisHistory.user_id == user_id)\
                 .order_by(AnalysisHistory.created_at.desc()).limit(limit).all()
        return [_analysis(r) for r in rows]


def get_analysis_by_session(session_id: str, user_id: str):
    with SessionLocal() as db:
        r = db.query(AnalysisHistory).filter(AnalysisHistory.session_id == session_id,
                                             AnalysisHistory.user_id == user_id).first()
        return _analysis(r) if r else None


# ------------------------------------------------------------- jira tickets
def save_ticket(user_id: str, ticket_key: str, ticket_url: str, summary: str,
                priority: str, is_demo: bool) -> str:
    with SessionLocal() as db:
        t = JiraTicket(id=str(uuid.uuid4()), user_id=user_id, ticket_key=ticket_key,
                       ticket_url=ticket_url, summary=summary, priority=priority,
                       is_demo=is_demo)
        db.add(t)
        db.commit()
        return t.id


def list_tickets(user_id: str, limit: int = 50) -> list:
    with SessionLocal() as db:
        rows = db.query(JiraTicket).filter(JiraTicket.user_id == user_id)\
                 .order_by(JiraTicket.created_at.desc()).limit(limit).all()
        return [{"id": t.id, "ticket_key": t.ticket_key, "ticket_url": t.ticket_url,
                 "summary": t.summary, "priority": t.priority, "is_demo": bool(t.is_demo),
                 "created_at": _iso(t.created_at)} for t in rows]