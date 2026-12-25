import pytest
from fastapi.testclient import TestClient

from app.modules.sandbox.manager import (
    FailClosedSandboxManager,
    LinuxGVisorSandboxManager,
    SandboxUnavailableError,
    build_docker_run_args,
)
from app.modules.sandbox.policy import (
    SandboxLimits,
    SandboxNetworkPolicy,
    SandboxPolicyViolationError,
    SandboxSpec,
    validate_sandbox_spec,
)
from app.modules.sandbox.redaction import redact_secrets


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
    args = build_docker_run_args(spec)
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
        "/api/v1/auth/register",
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


def test_linux_gvisor_manager_create_execute_destroy_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    class _FakeProc:
        def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _fake_run(args, **kwargs):
        calls.append(list(args))
        if args[:2] == ["docker", "exec"]:
            return _FakeProc(0, stdout="passed token=ghp_1234567890abcdefghijklmnop", stderr="")
        return _FakeProc(0, stdout="cid123", stderr="")

    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": True, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr("app.modules.sandbox.manager.subprocess.run", _fake_run)

    mgr = LinuxGVisorSandboxManager()
    handle = mgr.create(_valid_spec())
    res = mgr.execute(handle, ["pytest", "-q"], timeout_seconds=30)
    mgr.destroy(handle)

    assert res.exit_code == 0
    assert "ghp_1234567890" not in res.stdout_redacted
    assert calls[0][:2] == ["docker", "run"]
    assert "--runtime" in calls[0] and "runsc" in calls[0]
    assert calls[1] == ["docker", "exec", handle.sandbox_id, "pytest", "-q"]
    assert calls[2] == ["docker", "rm", "-f", handle.sandbox_id]
