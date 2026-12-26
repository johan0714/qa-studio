"""Pruebas unitarias de políticas, configuración, allowlist y límites del servicio Runner."""

from __future__ import annotations

import io
import tarfile

import pytest

from runner.service.command_policy import validate_allowed_command
from runner.service.config import RunnerSettings
from runner.service.docker_runtime import build_docker_run_args, sanitize_workspace_tar
from runner.service.policy import (
    RunnerNetworkPolicy,
    RunnerPolicyViolationError,
    RunnerSandboxLimits,
    RunnerSandboxSpec,
    validate_runner_sandbox_spec,
)
from runner.service.redaction import redact_runner_output


def _valid_runner_spec(**overrides) -> RunnerSandboxSpec:
    base = {
        "sandbox_id": "qa-unit-001",
        "audit_id": "audit-u1",
        "project_id": "proj-u1",
        "image": "qa-studio-runner:base",
    }
    base.update(overrides)
    return RunnerSandboxSpec(**base)


def test_runner_settings_production_safety() -> None:
    bad = RunnerSettings(runner_environment="production", runner_api_token="short")
    with pytest.raises(RuntimeError, match="RUNNER_API_TOKEN"):
        bad.validate_security()

    ok = RunnerSettings(
        runner_environment="production",
        runner_api_token="r" * 40,
        runner_runtime="gvisor",
    )
    ok.validate_security()


def test_runner_build_docker_run_args_applies_section_13_controls() -> None:
    spec = _valid_runner_spec(
        limits=RunnerSandboxLimits(
            cpu_limit=0.5, memory_mb=512, pids_limit=128, disk_mb=256, timeout_seconds=120
        )
    )
    args = build_docker_run_args(spec, allowed_images=frozenset({"qa-studio-runner:base"}))
    assert args[:3] == ["docker", "run", "--detach"]
    assert "--runtime" in args and "runsc" in args
    assert "--user" in args and "65532:65532" in args
    assert "--cap-drop" in args and "ALL" in args
    assert "no-new-privileges:true" in args
    assert "--read-only" in args
    assert "--network" in args and "none" in args
    assert "--cpus" in args and "0.5" in args
    assert "--memory" in args and "512m" in args
    assert "--pids-limit" in args and "128" in args


@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"privileged": True},
        {"uid": 0},
        {"gid": 0},
        {"read_only_rootfs": False},
        {"drop_all_caps": False},
        {"no_new_privileges": False},
        {"mounts": ("/var/run/docker.sock:/var/run/docker.sock",)},
        {"mounts": ("/tmp/host:/workspace",)},
        {"image": "ubuntu:latest"},
        {"limits": RunnerSandboxLimits(cpu_limit=16.0)},
        {"limits": RunnerSandboxLimits(memory_mb=64)},
        {"limits": RunnerSandboxLimits(pids_limit=4096)},
        {"limits": RunnerSandboxLimits(timeout_seconds=5)},
        {"network": RunnerNetworkPolicy(block_internal_networks=False)},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("169.254.169.254/32",))},
    ],
)
def test_runner_policy_rejects_unsafe_specs(bad_overrides: dict) -> None:
    with pytest.raises(RunnerPolicyViolationError):
        validate_runner_sandbox_spec(
            _valid_runner_spec(**bad_overrides),
            allowed_images=frozenset({"qa-studio-runner:base"}),
        )


@pytest.mark.parametrize(
    "allowed_cmd",
    [
        ["pytest", "-q"],
        ["pytest", "-q", "tests/test_billing.py"],
        ["pytest", "-q", "-k", "billing"],
        ["bandit", "-r", ".", "-q"],
        ["npx", "playwright", "test", "--reporter=list"],
        ["npx", "--no-install", "playwright", "test", "e2e/login.spec.ts", "--reporter=list"],
    ],
)
def test_command_allowlist_accepts_expected_qa_commands(allowed_cmd: list[str]) -> None:
    assert validate_allowed_command(allowed_cmd) == allowed_cmd


@pytest.mark.parametrize(
    "forbidden_cmd",
    [
        [],
        ["sh", "-c", "id"],
        ["bash", "-c", "cat /etc/shadow"],
        ["python", "-c", "import os; os.system('id')"],
        ["pytest", "--override-ini=x=y"],
        ["pytest", "-q", "../secret.py"],
        ["pytest", "-q", "tests/test_a.py; id"],
        ["bandit", "-r", "/etc"],
        ["npx", "evil-pkg"],
    ],
)
def test_command_allowlist_blocks_arbitrary_or_malicious_commands(
    forbidden_cmd: list[str],
) -> None:
    with pytest.raises(RunnerPolicyViolationError):
        validate_allowed_command(forbidden_cmd)


def test_sanitize_workspace_tar_strips_traversal_and_symlinks() -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        # Archivo válido
        good_data = b"def test_ok(): assert True\n"
        good_info = tarfile.TarInfo("tests/test_ok.py")
        good_info.size = len(good_data)
        tf.addfile(good_info, io.BytesIO(good_data))

        # Path traversal peligroso
        bad_info = tarfile.TarInfo("../../etc/evil")
        bad_info.size = 4
        tf.addfile(bad_info, io.BytesIO(b"evil"))

        # Symlink peligroso
        sym = tarfile.TarInfo("link_to_etc")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)

    cleaned = sanitize_workspace_tar(buf.getvalue(), max_bytes=1024 * 1024)
    with tarfile.open(fileobj=io.BytesIO(cleaned), mode="r:") as out_tf:
        names = out_tf.getnames()
    assert names == ["tests/test_ok.py"]


def test_runner_redaction_strips_sensitive_tokens() -> None:
    raw = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload\nSECRET=MY_SUPER_TOKEN_99\n"
    redacted = redact_runner_output(raw, extra_secrets=("MY_SUPER_TOKEN_99",))
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "MY_SUPER_TOKEN_99" not in redacted
