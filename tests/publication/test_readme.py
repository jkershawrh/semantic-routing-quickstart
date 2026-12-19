"""Publication gate: the README must keep its promises."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text()


def test_readme_states_what_it_does_not_claim():
    assert "does not" in README.lower(), "README must state its limits"


def test_readme_documents_the_env_contract():
    for var in ("SMALL_BASE_URL", "ROUTER_CONFIG", "ROUTER_CLASSIFIER"):
        assert var in README, f"README must document {var}"


def test_readme_has_no_credential_or_provider_url():
    assert "sk-" not in README
    assert "api.openai.com" not in README
    # no URL carrying inline credentials
    assert not re.search(r"https?://[^\s/]*:[^\s/]*@", README)


def test_no_backend_url_in_policy_file():
    policy = (ROOT / "src" / "routes.yaml").read_text()
    assert "http" not in policy, "routes.yaml must reference env vars, not URLs"


def test_labels_in_policy_match_documented_tiers():
    import yaml
    policy = yaml.safe_load((ROOT / "src" / "routes.yaml").read_text())
    documented = {"SIMPLE", "MEDIUM", "COMPLEX", "REASONING", "CODE", "VISION", "LONG", "XLONG"}
    assert documented.issubset(set(policy["labels"]))
