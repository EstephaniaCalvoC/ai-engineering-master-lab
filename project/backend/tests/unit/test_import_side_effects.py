"""Importing the app must not load environment variables from a file, or use the network."""

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).parents[2]

# Run in a new process, because LiteLLM acts when it is first imported
SCRIPT = """
import socket
import dotenv

calls = []
dotenv.load_dotenv = lambda *args, **kwargs: calls.append("load_dotenv")

def no_network(host, *args, **kwargs):
    calls.append(f"lookup {host}")
    raise OSError("no network in this test")

socket.getaddrinfo = no_network

from app.services.llm import build_adapter

build_adapter("anthropic", "claude-haiku-5-5", "test-key", 100)
build_adapter("openai", "gpt-6-luna", "test-key", 100)
print(calls)
"""


def test_importing_the_llm_layer_has_no_side_effects(tmp_path):
    # Only what Python needs, so no LITELLM_ variable comes from the test's environment
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(BACKEND_DIR)}

    done = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )

    assert done.stdout.strip().splitlines()[-1] == "[]"
