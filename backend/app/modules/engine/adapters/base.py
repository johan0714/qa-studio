from dataclasses import dataclass, field
from typing import Protocol

from app.db.models import ProjectBusinessRule, TestRunnerType


@dataclass(frozen=True)
class DiscoveredFunctionality:
    module: str
    name: str
    description: str
    is_critical: bool = False


@dataclass(frozen=True)
class PlannedTestCase:
    functionality_name: str
    category: str  # normal | negative | boundary
    title: str
    preconditions: str
    inputs: dict = field(default_factory=dict)
    expected_result: str = ""
    requires_rule_confirmation: bool = False
    rule_confirmed: bool = True
    runner_type: TestRunnerType = TestRunnerType.pytest


class StackAdapter(Protocol):
    name: str

    def matches(self, files: list[str]) -> bool: ...

    def analyze_architecture(self, files: list[str]) -> dict: ...

    def discover_functionalities(
        self,
        files: list[str],
        critical_keywords: tuple[str, ...] = (),
    ) -> list[DiscoveredFunctionality]: ...

    def build_test_plan(
        self,
        functionalities: list[DiscoveredFunctionality],
        business_rules: list[ProjectBusinessRule],
    ) -> list[PlannedTestCase]: ...
