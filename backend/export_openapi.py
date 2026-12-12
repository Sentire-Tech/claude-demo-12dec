"""Write backend/openapi.json. Run: uv run python -m backend.export_openapi"""

import json
from pathlib import Path

from backend.app import app

path = Path(__file__).parent / "openapi.json"
path.write_text(json.dumps(app.openapi(), indent=2))
print("wrote", path)
