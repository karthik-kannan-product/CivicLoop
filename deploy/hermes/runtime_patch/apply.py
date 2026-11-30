"""Hash-guarded, one-file patch for the reviewed Hermes auxiliary HTTP lane."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path

SOURCE_SHA256 = "7c7aafb024aea1df5a6d27ae1ad6a68bccf1d95431d17e78577b340debee5b14"

HELPER = """

def _civicloop_nonstream_kwargs(client, kwargs):
    from hermes_cli.config import load_config_readonly
    from urllib.parse import urlsplit
    config = load_config_readonly() or {}
    if config.get("auxiliary", {}).get("civicloop_nonstreaming") is not True:
        return None
    url = urlsplit(str(getattr(client, "base_url", "")))
    if (url.scheme != "http" or url.hostname != "127.0.0.1"
            or url.path.rstrip("/") != "/v1" or url.username or url.password
            or url.query or url.fragment or not url.port
            or kwargs.get("model") != "civicloop-default"):
        raise RuntimeError("CivicLoop auxiliary route unavailable")
    bounded = dict(kwargs)
    bounded.pop("stream_options", None)
    bounded["stream"] = False
    return bounded
"""


def render_replacement(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("source drift: agent/auxiliary_client.py")
    text = source.decode("utf-8")
    lines = text.splitlines(keepends=True)
    tree = ast.parse(text)
    targets = {
        "_create_with_progress_once": "_client_streams_internally",
        "_acreate_with_progress": "_async_client_streams_internally",
    }
    changes = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in targets:
            continue
        transform = "    kwargs = bypass_chat_sdk_request_transform(kwargs, client)\n"
        condition = (
            "    if (not _aux_progress_active() and not force_stream) "
            f"or {targets[node.name]}(client):\n"
        )
        body = lines[node.lineno - 1 : node.end_lineno]
        if body.count(transform) != 1 or body.count(condition) != 1:
            raise ValueError("auxiliary function structure drift")
        changes[node.lineno - 1 + body.index(transform)] = transform + (
            "    bounded = _civicloop_nonstream_kwargs(client, kwargs)\n"
            "    if bounded is not None:\n"
            "        kwargs = bounded\n"
        )
        changes[node.lineno - 1 + body.index(condition)] = (
            "    if bounded is not None or (\n"
            "        (not _aux_progress_active() and not force_stream)\n"
            f"        or {targets[node.name]}(client)\n"
            "    ):\n"
        )
    if len(changes) != 4:
        raise ValueError("auxiliary function structure drift")
    for offset, code in changes.items():
        lines[offset] = code
    result = ("".join(lines) + HELPER).encode("utf-8")
    ast.parse(result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--print-hash", action="store_true")
    args = parser.parse_args()
    target = args.root / "agent/auxiliary_client.py"
    replacement = render_replacement(target.read_bytes())
    digest = hashlib.sha256(replacement).hexdigest()
    if args.print_hash:
        print(digest)
        return
    manifest = json.loads(Path(__file__).with_name("manifest.json").read_text())
    entry = manifest["files"][0]
    if entry["path"] != "agent/auxiliary_client.py" or digest != entry["replacement_sha256"]:
        raise SystemExit("replacement drift: agent/auxiliary_client.py")
    target.write_bytes(replacement)


if __name__ == "__main__":
    main()
