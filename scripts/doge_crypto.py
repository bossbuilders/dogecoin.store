"""Compatibility shim: the verifier now lives in store/dogecrypto.py (stdlib only)."""
import importlib.util
import os

_spec = importlib.util.spec_from_file_location(
    "store_dogecrypto", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "store", "dogecrypto.py"))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})
