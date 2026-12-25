import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class GitHubInstallationCreate(BaseModel):
    installation_id: int = Field(gt=0)
    account_login: str = Field(min_length=1, max_length=120)
    account_type: str = Field(default="Organization", max_length=40)
    permissions_json: dict = Field(default_factory=dict)


class GitHubInstallationResponse(BaseModel):
    id: uuid.UUID
    installation_id: int
    account_login: str
    account_type: str
    permissions_json: dict
    revoked_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class GitHubResolveRequest(BaseModel):
    repository: str = Field(min_length=3, max_length=300)
    github_installation_id: uuid.UUID | None = None


class GitHubBranchInfo(BaseModel):
    name: str
    commit_sha: str


class GitHubResolveResponse(BaseModel):
    owner: str
    repo: str
    default_branch: str
    is_private: bool
    description: str
    language: str
    branches: list[GitHubBranchInfo]
