import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.modules.sandbox.manager import (
    FailClosedSandboxManager,
    SandboxUnavailableError,
)
from app.modules.sandbox.policy import (
    SandboxLimits,
    SandboxNetworkPolicy,
    SandboxPolicyViolationError,
    SandboxSpec,
    validate_sandbox_spec,
)
from app.modules.sandbox.redaction import redact_secrets
from runner.service.docker_runtime import build_docker_run_args
from runner.service.policy import RunnerSandboxSpec


def _valid_spec(**overrides) -> SandboxSpec:
    base = {
        "sandbox_id": "qa-audit-001",
        "audit_id": "audit-1",
        "project_id": "proj-1",
        "image": "qa-studio-runner:base",
    }
    base.update(overrides)
    return SandboxSpec(**base)


def test_validate_sandbox_spec_accepts_hardened_default() -> None:
    spec = _valid_spec()
    validate_sandbox_spec(spec)
    runner_spec = RunnerSandboxSpec(
        sandbox_id=spec.sandbox_id,
        audit_id=spec.audit_id,
        project_id=spec.project_id,
        image=spec.image,
    )
    args = build_docker_run_args(
        runner_spec, allowed_images=frozenset({"qa-studio-runner:base"})
    )
    assert "--runtime" in args and "runsc" in args
    assert "--user" in args and "65532:65532" in args
    assert "--cap-drop" in args and "ALL" in args
    assert "--read-only" in args
    assert "no-new-privileges:true" in args
    assert "--network" in args and "none" in args


@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"privileged": True},
        {"uid": 0},
        {"read_only_rootfs": False},
        {"drop_all_caps": False},
        {"no_new_privileges": False},
        {"mounts": ("/var/run/docker.sock:/var/run/docker.sock",)},
        {"limits": SandboxLimits(timeout_seconds=0)},
        {"limits": SandboxLimits(memory_mb=64)},
        {"network": SandboxNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("169.254.169.254/32",))},
        {"network": SandboxNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("10.0.0.0/8",))},
        {"network": SandboxNetworkPolicy(block_internal_networks=False)},
    ],
)
def test_validate_sandbox_spec_blocks_unsafe_configs(bad_overrides: dict) -> None:
    with pytest.raises(SandboxPolicyViolationError):
        validate_sandbox_spec(_valid_spec(**bad_overrides))


def test_redact_secrets_strips_tokens_urls_and_explicit_values() -> None:
    raw = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456\n"
        "GITHUB=ghp_1234567890abcdefghijklmnop\n"
        "DB=postgresql://admin:MyDbPass!@db.internal:5432/app\n"
        "password=super_secret_pw\n"
        "custom=CUSTOM_SECRET_VALUE_42\n"
    )
    cleaned = redact_secrets(raw, extra_secrets=("CUSTOM_SECRET_VALUE_42",))
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "ghp_1234567890" not in cleaned
    assert "MyDbPass!" not in cleaned
    assert "super_secret_pw" not in cleaned
    assert "CUSTOM_SECRET_VALUE_42" not in cleaned
    assert "[REDACTED" in cleaned


def test_fail_closed_manager_blocks_without_linux_gvisor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    manager = FailClosedSandboxManager()
    assert manager.is_available() is False
    with pytest.raises(SandboxUnavailableError):
        manager.create(_valid_spec())


def test_sandbox_policy_endpoint_requires_auth_and_reports_controls(client: TestClient) -> None:
    assert client.get("/api/v1/sandbox/policy").status_code == 401

    reg = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "sec@qastudio.example",
            "full_name": "Sec Auditor",
            "password": "StrongPassword!789",
        },
    )
    token = reg.json()["access_token"]
    resp = client.get("/api/v1/sandbox/policy", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["enforced_controls"]["privileged_allowed"] is False
    assert body["enforced_controls"]["non_root_uid"] == 65532
    assert body["enforced_controls"]["modifies_original_repo"] is False
    assert "runtime_detected" in body["capability"]
    assert "runtime_registered" in body["capability"]
    assert "runtime_tested" in body["capability"]
    assert "ready_for_production" in body["capability"]
