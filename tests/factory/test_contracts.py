from pathlib import Path

import yaml

from factory_app.agents import (
    coder_agent,
    evidence_agent,
    intake_agent,
    planner_agent,
    reviewer_agent,
    security_agent,
    test_analyst_agent,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = ROOT / "factory_app" / "contracts"

REQUIRED_CONTRACT_FIELDS = {
    "agent",
    "role",
    "goal",
    "input_context",
    "allowed_tools",
    "denied_tools",
    "output_schema",
    "stop_conditions",
    "human_escalation",
}

AGENT_REGISTRY = {
    "intake": intake_agent,
    "planner": planner_agent,
    "coder": coder_agent,
    "test_analyst": test_analyst_agent,
    "reviewer": reviewer_agent,
    "security": security_agent,
    "evidence": evidence_agent,
}

READ_ONLY_AGENTS = {"intake", "planner", "reviewer", "security"}
WRITE_TOOLS = {"write_src_file", "write_test_file", "git_commit"}

def _load_contract(agent_id: str) -> dict:
    path = CONTRACTS_DIR / f"{agent_id}.yaml"
    assert path.is_file(), f"Missing contract file: {path.relative_to(ROOT)}"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"Contract {path.name} must parse to a YAML mapping"
    return data


def _tool_name(tool: object) -> str:
    name = getattr(tool, "name", None) or getattr(tool, "__name__", None)
    return str(name) if name else type(tool).__name__

def test_required_repository_contract_files_exist():
    required = [
        "AGENTS.md",
        "docs/REQUIREMENTS.md",
        "docs/SPEC.md",
        "docs/ARCHITECTURE.md",
        "docs/REPO_MAP.md",
        "factory_app/agent.py",
        "factory_app/agents.py",
        "factory_app/tools.py",
    ]
    missing = [path for path in required if not (ROOT / path).is_file()]
    assert not missing, f"Missing contract files: {missing}"


def test_change_requests_exist():
    assert len(list((ROOT / "change_requests").glob("CR-*.md"))) >= 5


def test_env_is_gitignored():
    assert ".env" in (ROOT / ".gitignore").read_text(encoding="utf-8")

def test_all_agent_yaml_contracts_have_required_fields():
    for agent_id in AGENT_REGISTRY:
        contract = _load_contract(agent_id)
        missing = REQUIRED_CONTRACT_FIELDS - set(contract.keys())
        assert not missing, f"{agent_id}.yaml missing fields: {sorted(missing)}"
        assert contract["agent"] == agent_id
        for key in ("input_context", "allowed_tools", "denied_tools", "stop_conditions"):
            assert contract[key], f"{agent_id}.yaml field {key!r} must not be empty"


def test_contract_allow_and_deny_lists_do_not_overlap():
    for agent_id in AGENT_REGISTRY:
        contract = _load_contract(agent_id)
        allowed = set(contract["allowed_tools"])
        denied = set(contract["denied_tools"])
        overlap = allowed & denied
        assert not overlap, f"{agent_id}.yaml has tools in both allow and deny: {overlap}"


def test_no_agent_is_allowed_to_merge():
    for agent_id, agent in AGENT_REGISTRY.items():
        contract = _load_contract(agent_id)
        assert "merge_pr" not in contract["allowed_tools"], f"{agent_id} cannot allow merge_pr"
        assert "merge_pr" in contract["denied_tools"], f"{agent_id} must explicitly deny merge_pr"
        actual_tools = {_tool_name(t) for t in agent.tools}
        assert "merge_pr" not in actual_tools, f"{agent_id} runtime tools cannot include merge_pr"


def test_read_only_agents_cannot_write_code_or_tests():
    for agent_id in READ_ONLY_AGENTS:
        contract = _load_contract(agent_id)
        allowed = set(contract["allowed_tools"])
        assert not (allowed & WRITE_TOOLS), f"{agent_id} contract grants write tools"
        actual_tools = {_tool_name(t) for t in AGENT_REGISTRY[agent_id].tools}
        assert not (actual_tools & WRITE_TOOLS), f"{agent_id} runtime grants write tools"


def test_runtime_agent_tools_respect_yaml_contracts():
    for agent_id, agent in AGENT_REGISTRY.items():
        contract = _load_contract(agent_id)
        allowed = set(contract["allowed_tools"])
        denied = set(contract["denied_tools"])
        actual_tools = {_tool_name(t) for t in agent.tools}
        unauthorized = actual_tools - allowed
        forbidden = actual_tools & denied
        assert not unauthorized, f"{agent_id} has unauthorized runtime tools: {unauthorized}"
        assert not forbidden, f"{agent_id} has denied runtime tools: {forbidden}"