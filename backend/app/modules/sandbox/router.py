from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.db.models import User
from app.modules.auth.dependencies import get_current_user
from app.modules.sandbox.manager import inspect_host_sandbox_capability
from app.modules.sandbox.policy import (
    BLOCKED_INTERNAL_CIDRS,
    FORBIDDEN_MOUNT_SUBSTRINGS,
    NON_ROOT_UID,
)

router = APIRouter(prefix="/sandbox", tags=["sandbox"])


@router.get("/policy")
def get_sandbox_policy(
    _: Annotated[User, Depends(get_current_user)],
    force_refresh: Annotated[bool, Query()] = False,
) -> dict:
    return {
        "capability": inspect_host_sandbox_capability(force_refresh=force_refresh),
        "enforced_controls": {
            "non_root_uid": NON_ROOT_UID,
            "privileged_allowed": False,
            "read_only_rootfs": True,
            "cap_drop": "ALL",
            "no_new_privileges": True,
            "default_network_mode": "none",
            "blocked_internal_cidrs": list(BLOCKED_INTERNAL_CIDRS),
            "forbidden_mounts": list(FORBIDDEN_MOUNT_SUBSTRINGS),
            "modifies_original_repo": False,
            "fail_closed_without_gvisor": True,
            "direct_backend_docker_access": False,
        },
    }
