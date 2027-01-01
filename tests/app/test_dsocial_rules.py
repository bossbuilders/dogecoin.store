"""The Python checker of the ÐSocial rules gives the recorded answer for every vector (dsocial/spec/vectors.jsonl)."""
import json
import os
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "dsocial")
sys.path.insert(0, os.path.join(ROOT, "rules"))
import dsocial_rules as rules  # noqa: E402

with open(os.path.join(ROOT, "spec", "vectors.jsonl"), encoding="utf-8") as f:
    VECTORS = [json.loads(line) for line in f]


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_vector(v):
    assert rules.answer(v["q"]) == v["want"]
