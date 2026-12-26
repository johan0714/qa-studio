"""Pruebas unitarias y de seguridad de políticas, configuración, allowlist y TAR del Runner."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from runner.service.command_policy import validate_allowed_command
from runner.service.config import RunnerSettings, get_runner_settings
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


def _pack_tar(
    members: list[tuple[tarfile.TarInfo, bytes | None]],
    *,
    mode: str = "w",
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for info, payload in members:
            if payload is not None:
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
            else:
                tf.addfile(info)
    return buf.getvalue()


def test_runner_settings_production_safety() -> None:
    bad = RunnerSettings(qa_runner_env="production", runner_api_token="short")
    with pytest.raises(RuntimeError, match="RUNNER_API_TOKEN"):
        bad.validate_security()

    placeholder = RunnerSettings(
        qa_runner_env="production",
        runner_api_token="replace-with-random-runner-token-min-32-chars",
    )
    with pytest.raises(RuntimeError, match="RUNNER_API_TOKEN"):
        placeholder.validate_security()

    empty_imgs = RunnerSettings(
        qa_runner_env="production",
        runner_api_token="r" * 40,
        runner_allowed_images=" , ",
    )
    with pytest.raises(RuntimeError, match="RUNNER_ALLOWED_IMAGES"):
        empty_imgs.validate_security()

    ok = RunnerSettings(
        qa_runner_env="production",
        runner_api_token="r" * 40,
        runner_runtime="gvisor",
    )
    ok.validate_security()
    assert ok.runner_environment == "production"


@pytest.mark.parametrize("ci_infra_value", ["github-hosted", "self-hosted", "arbitrary-ci-value"])
def test_runner_settings_ignores_github_actions_runner_environment_var(
    monkeypatch: pytest.MonkeyPatch, ci_infra_value: str
) -> None:
    """GitHub Actions define RUNNER_ENVIRONMENT=github-hosted; no debe colisionar con QA_RUNNER_ENV."""
    monkeypatch.setenv("RUNNER_ENVIRONMENT", ci_infra_value)
    monkeypatch.delenv("QA_RUNNER_ENV", raising=False)
    get_runner_settings.cache_clear()

    settings = get_runner_settings()
    assert settings.qa_runner_env == "development"
    assert settings.runner_environment == "development"


@pytest.mark.parametrize("valid_env", ["development", "staging", "production", "test"])
def test_runner_settings_accepts_valid_qa_runner_env_values(
    monkeypatch: pytest.MonkeyPatch, valid_env: str
) -> None:
    monkeypatch.setenv("QA_RUNNER_ENV", valid_env)
    monkeypatch.setenv("RUNNER_API_TOKEN", "z" * 40)
    get_runner_settings.cache_clear()

    settings = get_runner_settings()
    assert settings.qa_runner_env == valid_env
    assert settings.runner_environment == valid_env


@pytest.mark.parametrize("invalid_env", ["github-hosted", "prod", "local", "unsafe", ""])
def test_runner_settings_rejects_invalid_qa_runner_env(
    monkeypatch: pytest.MonkeyPatch, invalid_env: str
) -> None:
    """Un valor no permitido en QA_RUNNER_ENV debe fallar estrictamente con ValidationError."""
    monkeypatch.setenv("QA_RUNNER_ENV", invalid_env)
    get_runner_settings.cache_clear()

    with pytest.raises(ValidationError):
        RunnerSettings()


def test_ci_workflows_never_enable_unsandboxed_execution() -> None:
    """Ningún workflow de GitHub Actions debe activar ejecución sin sandbox."""
    workflows_dir = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    for wf in workflows_dir.glob("*.yml"):
        text = wf.read_text(encoding="utf-8")
        assert 'ALLOW_UNSANDBOXED_DEV_RUNNER: "true"' not in text
        assert "ALLOW_UNSANDBOXED_DEV_RUNNER: true" not in text
        assert "ALLOW_UNSANDBOXED_DEV_RUNNER=true" not in text


def test_runner_build_docker_run_args_applies_section_13_controls() -> None:
    spec = _valid_runner_spec(
        env={"APP_ENV": "test", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        limits=RunnerSandboxLimits(
            cpu_limit=0.5, memory_mb=512, pids_limit=128, disk_mb=256, timeout_seconds=120
        ),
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
    assert "--memory-swap" in args and "512m" in args
    assert "--pids-limit" in args and "128" in args
    assert "--env" in args and "APP_ENV=test" in args


def test_runner_policy_accepts_public_egress_cidr() -> None:
    spec = _valid_runner_spec(
        network=RunnerNetworkPolicy(
            mode="egress_allowlist",
            allowed_cidrs=("1.1.1.1/32",),
            block_internal_networks=True,
        )
    )
    validate_runner_sandbox_spec(spec, allowed_images=frozenset({"qa-studio-runner:base"}))


@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"sandbox_id": "../escape"},
        {"sandbox_id": "a"},
        {"audit_id": "   "},
        {"project_id": ""},
        {"privileged": True},
        {"uid": 0},
        {"gid": 0},
        {"read_only_rootfs": False},
        {"drop_all_caps": False},
        {"no_new_privileges": False},
        {"mounts": ("/var/run/docker.sock:/var/run/docker.sock",)},
        {"mounts": ("/tmp/host:/workspace",)},
        {"image": "ubuntu:latest"},
        {"env": {"bad-env-key": "1"}},
        {"env": {"123INVALID": "1"}},
        {"limits": RunnerSandboxLimits(cpu_limit=0.0)},
        {"limits": RunnerSandboxLimits(cpu_limit=16.0)},
        {"limits": RunnerSandboxLimits(memory_mb=64)},
        {"limits": RunnerSandboxLimits(memory_mb=32768)},
        {"limits": RunnerSandboxLimits(pids_limit=8)},
        {"limits": RunnerSandboxLimits(pids_limit=4096)},
        {"limits": RunnerSandboxLimits(disk_mb=32)},
        {"limits": RunnerSandboxLimits(disk_mb=8192)},
        {"limits": RunnerSandboxLimits(timeout_seconds=5)},
        {"limits": RunnerSandboxLimits(timeout_seconds=7200)},
        {"network": RunnerNetworkPolicy(block_internal_networks=False)},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("127.0.0.1/32",))},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("10.0.0.1/32",))},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("172.16.0.1/32",))},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("192.168.1.1/32",))},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("169.254.169.254/32",))},
        {"network": RunnerNetworkPolicy(mode="egress_allowlist", allowed_cidrs=("not-a-cidr",))},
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
        ["pytest", "-v", "--tb=short", "tests/test_billing.py::test_checkout"],
        ["pytest", "-q", "-k", "billing or invoice"],
        ["bandit", "-r", ".", "-q"],
        ["npx", "playwright", "test", "--reporter=list"],
        [
            "npx",
            "--no-install",
            "playwright",
            "test",
            "e2e/login.spec.ts",
            "--grep",
            "login flow",
            "--reporter=list",
        ],
    ],
)
def test_command_allowlist_accepts_expected_qa_commands(allowed_cmd: list[str]) -> None:
    assert validate_allowed_command(allowed_cmd) == allowed_cmd


@pytest.mark.parametrize(
    "forbidden_cmd",
    [
        [],
        [""],
        ["sh", "-c", "id"],
        ["bash", "-c", "cat /etc/shadow"],
        ["curl", "http://169.254.169.254/latest/meta-data"],
        ["python", "-c", "import os; os.system('id')"],
        ["pytest", "--override-ini=x=y"],
        ["pytest", "--rootdir=/etc"],
        ["pytest", "-k"],
        ["pytest", "-k", "-badflag"],
        ["pytest", "-k", "a" * 121],
        ["pytest", "-k", "ok;id"],
        ["pytest", "-k", "bad$(whoami)"],
        ["pytest", "-q", "../secret.py"],
        ["pytest", "-q", "/etc/passwd"],
        ["pytest", "-q", "C:/Windows/win.ini"],
        ["pytest", "-q", r"tests\..\secret.py"],
        ["pytest", "-q", "tests/test_a.py::../evil"],
        ["pytest", "-q", "tests/test_a.py; id"],
        ["pytest", "-q", "tests/test_a.py?bad=1"],
        ["bandit", "-r", "/etc"],
        ["npx", "evil-pkg"],
        ["npx", "playwright", "test", "--grep"],
        ["npx", "playwright", "test", "--config=/etc/passwd"],
        ["npx", "playwright", "test", "../escape.spec.ts"],
    ],
)
def test_command_allowlist_blocks_arbitrary_or_malicious_commands(
    forbidden_cmd: list[str],
) -> None:
    with pytest.raises(RunnerPolicyViolationError):
        validate_allowed_command(forbidden_cmd)


def test_sanitize_workspace_tar_accepts_clean_nested_files_and_dirs() -> None:
    dir_info = tarfile.TarInfo("tests")
    dir_info.type = tarfile.DIRTYPE
    file_info = tarfile.TarInfo("tests/test_ok.py")
    file_info.mode = 0o777  # Debe normalizarse a 0o644
    raw = _pack_tar([(dir_info, None), (file_info, b"def test_ok(): assert True\n")])

    cleaned = sanitize_workspace_tar(raw, max_bytes=1024 * 1024)
    with tarfile.open(fileobj=io.BytesIO(cleaned), mode="r:") as out_tf:
        members = {m.name: m for m in out_tf.getmembers()}
    assert set(members.keys()) == {"tests", "tests/test_ok.py"}
    assert members["tests"].mode == 0o755
    assert members["tests/test_ok.py"].mode == 0o644


@pytest.mark.parametrize(
    ("bad_name", "member_type", "linkname", "expected_err"),
    [
        ("../../etc/evil", tarfile.REGTYPE, "", "escape de directorio"),
        ("/etc/passwd", tarfile.REGTYPE, "", "Ruta absoluta"),
        ("C:/Windows/win.ini", tarfile.REGTYPE, "", "Ruta absoluta"),
        (r"tests\..\..\evil.py", tarfile.REGTYPE, "", "insegura"),
        ("link_to_etc", tarfile.SYMTYPE, "/etc/passwd", "enlaces simbólicos"),
        ("hardlink_etc", tarfile.LNKTYPE, "/etc/shadow", "enlaces simbólicos"),
        ("dev_null", tarfile.CHRTYPE, "", "dispositivos especiales"),
        ("dev_sda", tarfile.BLKTYPE, "", "dispositivos especiales"),
        ("pipe_fifo", tarfile.FIFOTYPE, "", "dispositivos especiales"),
    ],
)
def test_sanitize_workspace_tar_rejects_malicious_entries_fail_closed(
    bad_name: str,
    member_type: bytes,
    linkname: str,
    expected_err: str,
) -> None:
    info = tarfile.TarInfo(bad_name)
    info.type = member_type
    if linkname:
        info.linkname = linkname
    payload = b"evil" if member_type == tarfile.REGTYPE else None
    raw = _pack_tar([(info, payload)])

    with pytest.raises(ValueError, match=expected_err):
        sanitize_workspace_tar(raw, max_bytes=1024 * 1024)


def test_sanitize_workspace_tar_enforces_size_compression_bomb_and_file_count_limits() -> None:
    # 1. Vacío y corrupto
    with pytest.raises(ValueError, match="vacío"):
        sanitize_workspace_tar(b"", max_bytes=1024)
    with pytest.raises(ValueError, match="inválido o corrupto"):
        sanitize_workspace_tar(b"not-a-valid-tar-archive", max_bytes=1024)

    # 2. Solo directorios (sin archivos regulares)
    d = tarfile.TarInfo("empty_dir")
    d.type = tarfile.DIRTYPE
    with pytest.raises(ValueError, match="no contiene archivos regulares"):
        sanitize_workspace_tar(_pack_tar([(d, None)]), max_bytes=1024 * 1024)

    # 3. Excede límite comprimido (`max_bytes`)
    small = _pack_tar([(tarfile.TarInfo("a.txt"), b"x" * 2048)])
    with pytest.raises(ValueError, match="límite permitido"):
        sanitize_workspace_tar(small, max_bytes=512)

    # 4. Bomba de compresión gzip: tamaño comprimido < max_bytes pero descomprimido > max_bytes * 4
    bomb_payload = b"A" * (64 * 1024)
    bomb_tar_gz = _pack_tar([(tarfile.TarInfo("bomb.txt"), bomb_payload)], mode="w:gz")
    assert len(bomb_tar_gz) < 4096
    with pytest.raises(ValueError, match="descomprimido"):
        sanitize_workspace_tar(bomb_tar_gz, max_bytes=4096)

    # 5. Límite de cantidad de archivos
    many = [(tarfile.TarInfo(f"f{i}.py"), b"x=1\n") for i in range(5)]
    with pytest.raises(ValueError, match="límite de archivos"):
        sanitize_workspace_tar(_pack_tar(many), max_bytes=1024 * 1024, max_files=3)


def test_runner_redaction_strips_sensitive_tokens_and_handles_empty() -> None:
    assert redact_runner_output("") == ""
    raw = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
        "SECRET=MY_SUPER_TOKEN_99\n"
        "ghp_1234567890abcdefghijklmnop\n"
        "postgresql://user:TopSecretPass@db.internal:5432/prod\n"
    )
    redacted = redact_runner_output(raw, extra_secrets=("MY_SUPER_TOKEN_99", "abc"))
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "MY_SUPER_TOKEN_99" not in redacted
    assert "ghp_1234567890" not in redacted
    assert "TopSecretPass" not in redacted
