"""Shared setup: data in a temp folder and no background scheduler."""

import os
import tempfile

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="agents-test-"))
os.environ["SCHEDULER"] = "0"
os.environ["EMBEDDINGS"] = "none"
os.environ.pop("OLLAMA_MODELS", None)
