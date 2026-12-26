import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = ""
    github_installation_id: uuid.UUID | None = None
    repository: str = Field(
        default="",
        max_length=300,
        description="URL de GitHub o formato owner/repo",
    )
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    target_branch: str = Field(default="main", min_length=1, max_length=120)
    language: str = Field(default="", max_length=80)
    framework: str = Field(default="", max_length=120)
    app_type: str = Field(default="web", max_length=80)
    database_engine: str = Field(default="", max_length=80)
    install_cmd: str = ""
    run_cmd: str = ""
    test_cmd: str = ""
    port: int | None = Field(default=None, ge=1, le=65535)
    special_instructions: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    github_installation_id: uuid.UUID | None = None
    repository: str | None = Field(default=None, max_length=300)
    default_branch: str | None = Field(default=None, min_length=1, max_length=120)
    target_branch: str | None = Field(default=None, min_length=1, max_length=120)
    language: str | None = Field(default=None, max_length=80)
    framework: str | None = Field(default=None, max_length=120)
    app_type: str | None = Field(default=None, max_length=80)
    database_engine: str | None = Field(default=None, max_length=80)
    install_cmd: str | None = None
    run_cmd: str | None = None
    test_cmd: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    special_instructions: str | None = None


class ProjectResponse(BaseModel):
    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    name: str
    description: str
    github_installation_id: uuid.UUID | None
    repo_owner: str
    repo_name: str
    default_branch: str
    target_branch: str
    language: str
    framework: str
    app_type: str
    database_engine: str
    install_cmd: str
    run_cmd: str
    test_cmd: str
    port: int | None
    special_instructions: str
    detected_config: dict
    is_configured: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProjectEnvVarUpsert(BaseModel):
    key: str = Field(min_length=1, max_length=120, pattern=r"^[A-Z_][A-Z0-9_]*$")
    value: str = Field(min_length=1, max_length=8000)
    is_secret: bool = True
    is_required: bool = True


class ProjectEnvVarResponse(BaseModel):
    id: uuid.UUID
    key: str
    is_secret: bool
    is_required: bool
    has_value: bool
    masked_preview: str
    created_at: datetime


class ProjectBusinessRuleCreate(BaseModel):
    module: str = Field(default="general", min_length=1, max_length=120)
    description: str = Field(min_length=3, max_length=2000)
    expected_behavior: str = Field(min_length=3, max_length=2000)
    is_critical: bool = False
    confirmed_by_user: bool = False


class ProjectBusinessRuleUpdate(BaseModel):
    module: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, min_length=3, max_length=2000)
    expected_behavior: str | None = Field(default=None, min_length=3, max_length=2000)
    is_critical: bool | None = None
    confirmed_by_user: bool | None = None


class ProjectBusinessRuleResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    module: str
    description: str
    expected_behavior: str
    is_critical: bool
    confirmed_by_user: bool
    confirmed_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ProjectDetectResponse(BaseModel):
    project: ProjectResponse
    commit_sha: str
    branch: str
    detected: dict
    missing_fields: list[str]
    truncated_tree: bool
