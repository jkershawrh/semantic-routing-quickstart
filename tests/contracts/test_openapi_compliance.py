"""Contract test: the OpenAPI document stays loadable and stays honest."""

from pathlib import Path

import yaml

CONTRACT = (
    Path(__file__).resolve().parents[2] / "contracts" / "openapi" / "semantic-router.yaml"
)


def test_openapi_loads():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    assert contract["openapi"].startswith("3.")
    assert "/v1/chat/completions" in contract["paths"]


def test_response_stamps_routing_headers():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    responses = contract["paths"]["/v1/chat/completions"]["post"]["responses"]
    headers = responses["200"]["headers"]
    assert set(headers) == {"X-Router-Label", "X-Router-Model"}


def test_contract_declares_advisory_model():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    schema = contract["paths"]["/v1/chat/completions"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert "advisory" in schema["properties"]["model"]["description"].lower()
