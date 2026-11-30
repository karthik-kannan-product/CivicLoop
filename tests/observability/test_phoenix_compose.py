from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPOSITORY_ROOT / "compose.observability.yaml"
EXPECTED_IMAGE = (
    "${PHOENIX_IMAGE:-docker.io/arizephoenix/phoenix:version-20.4.0-nonroot"
    "@sha256:5605acbd1f6c7b0f425e52080aed303818f322a46174a8e60332868bbe015b07}"
)
EXPECTED_INIT_IMAGE = (
    "busybox:1.37.0-musl"
    "@sha256:fc6dddc4c44b1bfe37f41cae8e67d1693828e8f42a91862816d7953e2c9d3f23"
)


def test_phoenix_is_optional_pinned_private_and_resource_bounded() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text())
    phoenix = compose["services"]["phoenix"]
    volume_init = compose["services"]["phoenix-volume-init"]

    assert phoenix["image"] == EXPECTED_IMAGE
    assert compose["x-phoenix-image-lock"]["target"] == (
        "docker.io/arizephoenix/phoenix:version-22.1.0-nonroot"
        "@sha256:c72f6ca6d61b19d1f037c4e0830d030ef219d6ef31076a7d2b8b0adc191dcccd"
    )
    assert compose["x-phoenix-image-lock"]["activation_allowed"] is False
    assert phoenix["profiles"] == ["observability"]
    assert phoenix["ports"] == ["127.0.0.1:6006:6006"]
    assert "4317" not in repr(phoenix.get("ports", []))
    assert phoenix["read_only"] is True
    assert phoenix["security_opt"] == ["no-new-privileges:true"]
    assert phoenix["environment"]["PHOENIX_ENABLE_AUTH"] == "True"
    assert phoenix["environment"]["PHOENIX_DISABLE_AGENT_ASSISTANT"] == "True"
    assert phoenix["environment"]["PHOENIX_AGENTS_DISABLE_BASH"] == "True"
    assert phoenix["environment"]["PHOENIX_AGENTS_ENABLE_MCP_CODE_MODE"] == "False"
    assert phoenix["environment"]["PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE"] == "True"
    assert phoenix["environment"]["PHOENIX_USE_SECURE_COOKIES"] == "True"
    assert phoenix["environment"]["PHOENIX_DEFAULT_RETENTION_POLICY_DAYS"] == "14"
    assert phoenix["volumes"] == ["phoenix-data:/data"]
    assert phoenix["deploy"]["resources"]["limits"] == {
        "cpus": "0.75",
        "memory": "768M",
    }
    assert phoenix["depends_on"] == {
        "phoenix-volume-init": {"condition": "service_completed_successfully"}
    }
    assert volume_init == {
        "image": EXPECTED_INIT_IMAGE,
        "profiles": ["observability"],
        "user": "0:0",
        "command": ["chown", "65532:65532", "/data"],
        "network_mode": "none",
        "read_only": True,
        "cap_drop": ["ALL"],
        "cap_add": ["CHOWN"],
        "security_opt": ["no-new-privileges:true"],
        "volumes": ["phoenix-data:/data"],
        "restart": "no",
    }


def test_app_exports_over_internal_http_without_readiness_dependency() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text())

    for service_name in ("web", "worker"):
        service = compose["services"][service_name]
        assert service["environment"]["CIVICLOOP_TELEMETRY_ENABLED"] == "true"
        assert service["environment"]["CIVICLOOP_TELEMETRY_ENDPOINT"] == (
            "http://phoenix:6006/v1/traces"
        )
        assert service["environment"]["CIVICLOOP_TELEMETRY_HEADERS_FILE"] == (
            "/run/secrets/phoenix-otlp-headers"
        )
        host_path = "${CIVICLOOP_PHOENIX_OTLP_HEADERS_HOST_PATH:"
        assert service["volumes"] == [
            f"{host_path}?Set an absolute host OTLP headers path}}:"
            "/run/secrets/phoenix-otlp-headers:ro"
        ]
        assert "phoenix" not in service.get("depends_on", {})

    assert compose["volumes"]["phoenix-data"] == {
        "name": "${PHOENIX_VOLUME_NAME:?Set the exact existing Phoenix volume name}",
        "external": True,
    }


def test_base_compose_remains_phoenix_free_and_independently_ready() -> None:
    base = yaml.safe_load((REPOSITORY_ROOT / "compose.yaml").read_text())

    assert "phoenix" not in base["services"]
    assert base["services"]["web"]["healthcheck"]
    assert all(
        "phoenix" not in service.get("depends_on", {})
        for service in base["services"].values()
    )
