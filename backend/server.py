"""ASGI entry point: `HADDI_PROJECT_DIR=/path/to/project uvicorn server:app --host 0.0.0.0 --port 8000`."""

import os

from core.api.app import create_app

_project_dir = os.environ.get("HADDI_PROJECT_DIR")
if not _project_dir:
    raise RuntimeError("HADDI_PROJECT_DIR must point to a project directory")

app = create_app(_project_dir)
