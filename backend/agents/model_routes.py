"""Pure, shared parsing for operator-enrolled Hermes routes."""

import hashlib
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelRoute:
    model: str
    input_price: int
    output_price: int

    @property
    def alias(self) -> str:
        identity = f"{self.model}:{self.input_price}:{self.output_price}".encode()
        return "civicloop-" + hashlib.sha256(identity).hexdigest()[:32]


def parse_routes(raw: str) -> dict[str, ModelRoute]:
    if len(raw) > 4096:
        raise ValueError("Hermes model route configuration is too large")

    def unique(pairs):
        parsed = dict(pairs)
        if len(parsed) != len(pairs):
            raise ValueError("Hermes model route is duplicated")
        return parsed

    value = json.loads(raw or "{}", object_pairs_hook=unique)
    if type(value) is not dict or len(value) > 16:
        raise ValueError("Hermes model routes must be a bounded object")
    routes = {}
    for model, prices in value.items():
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}", model)
            or type(prices) is not list
            or len(prices) != 2
            or any(type(price) is not int or not 0 < price <= 1_000_000_000 for price in prices)
        ):
            raise ValueError("Hermes route requires an OpenAI model ID and trusted prices")
        routes[model] = ModelRoute(model, *prices)
    return routes
