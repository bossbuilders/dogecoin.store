"""Print today's DogeWorld as the ÐWorld Engine's starting state (read-only). Run on the store server:
    python3 scripts/world_genesis.py > world-genesis-parts.json
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from store.app import create_app  # noqa: E402

app = create_app(os.environ.get("STORE_ENV", "production"))
with app.app_context():
    from store.world_genesis import export_json
    print(export_json())
