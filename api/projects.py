from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import Optional
from auth.security import get_current_user_id

from database import repo

router = APIRouter(prefix="/api/projects", tags=["projects"])

class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = ""
    frontend: Optional[str] = ""
    backend: Optional[str] = ""
    database: Optional[str] = ""
    cloud: Optional[str] = ""
    test_framework: Optional[str] = "pytest"
    language: Optional[str] = "python"
    jira_project_key: Optional[str] = "QA"

class ProjectResponse(BaseModel):
    id: str
    name: str
    description: str
    tech_stack: dict
    test_framework: str
    language: str
    jira_project_key: str
    user_id: str

def _public(p: dict) -> dict:
    """The fields the frontend gets back for a project."""
    return {k: p[k] for k in ("id", "name", "description", "tech_stack",
                              "test_framework", "language", "jira_project_key")}

@router.post("/create")
def create_project(data: ProjectCreate, user_id: str = Depends(get_current_user_id)):
    project = repo.create_project(user_id, {
        "name": data.name,
        "description": data.description,
        "tech_stack": {
            "frontend": data.frontend,
            "backend": data.backend,
            "database": data.database,
            "cloud": data.cloud
        },
        "test_framework": data.test_framework,
        "language": data.language,
        "jira_project_key": data.jira_project_key,
    })
    return {
        "message": "Project created successfully",
        "project_id": project["id"],
        "name": project["name"]
    }

@router.get("/list")
def list_projects(user_id: str = Depends(get_current_user_id)):
    return {"projects": [_public(p) for p in repo.list_projects(user_id)]}

@router.get("/{project_id}")
def get_project(project_id: str, user_id: str = Depends(get_current_user_id)):
    project = repo.get_project(project_id, user_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return _public(project)

@router.delete("/{project_id}")
def delete_project(project_id: str, user_id: str = Depends(get_current_user_id)):
    if not repo.delete_project(project_id, user_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return {"message": "Project deleted"}