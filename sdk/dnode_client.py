# MIT licence, (c) 2026 Bâtisseurs Entrepreneurs Inc. Full text: https://github.com/bossbuilders/dogecoin.store/blob/main/sdk/LICENSE
"""Ðnode services from Python. One file, standard library only: copy it into your project (BossOS, SEV, anything).

    from dnode_client import Dnode
    d = Dnode("https://dogecoin.store", os.environ["DNODE_KEY"])     # a key from /infrastructure; keep it on a server
    job = d.run("sum", b"1 2 3", request_key="order-42")             # waits; the same request_key never runs or bills twice
    print(job["output"])
"""
import base64
import json
import time
import urllib.error
import urllib.request


class DnodeError(Exception):
    pass


class Dnode:
    def __init__(self, base, key=None, timeout=30):
        if not base.startswith("https://") and not base.startswith(("http://127.0.0.1", "http://localhost")):
            raise DnodeError("Use https, so the key can't be read on the way.")
        self.base, self.key, self.timeout = base.rstrip("/") + "/network/api/v1", key, timeout

    def _call(self, path, body=None, raw=False):
        headers = {"Accept": "application/json", "User-Agent": "dnode-client/1"}
        if self.key and path.startswith("/services"):
            headers["Authorization"] = f"Bearer {self.key}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read()).get("error")
            except ValueError:
                why = None
            raise DnodeError(why or f"HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise DnodeError(f"Ðnode can't be reached: {e}") from None
        return data if raw else json.loads(data)

    # jobs
    def submit(self, runner, data, private=False, request_key=None):
        return self._call("/services/jobs", {"runner": runner, "input_base64": base64.b64encode(data).decode(), "private": private, "request_key": request_key})["id"]

    def job(self, job_id):
        j = self._call(f"/services/jobs/{job_id}")["job"]
        if "output_base64" in j:
            j["output"] = base64.b64decode(j.pop("output_base64"))
        return j

    def wait(self, job_id, timeout=600, every=3):
        end = time.time() + timeout
        while True:
            j = self.job(job_id)
            if j["status"] == "done":
                return j
            if j["status"] in ("failed", "cancelled"):
                raise DnodeError(j["detail"] or j["status"])
            if time.time() > end:
                raise DnodeError(f"Still {j['status']} after {timeout} seconds (job {job_id}).")
            time.sleep(every)

    def run(self, runner, data, private=False, request_key=None, **wait):
        return self.wait(self.submit(runner, data, private, request_key), **wait)

    def cancel(self, job_id):
        return self._call(f"/services/jobs/{job_id}/cancel", {})["ok"]

    def dispute(self, job_id, reason):
        return self._call(f"/services/jobs/{job_id}/dispute", {"reason": reason})["ok"]

    # AI
    def models(self):
        return self._call("/services/models")["models"]

    def ask(self, model, prompt, private=False, request_key=None, **wait):
        j = self._call("/services/ai", {"model": model, "prompt": prompt, "private": private, "request_key": request_key})
        return self.wait(j["id"], **wait)["output"].decode("utf-8", "replace")

    # assets on Dogecoin (public: no key needed)
    def follow_asset(self, asset_id):
        return self._call("/assets", {"id": asset_id})["asset"]

    def asset(self, asset_id):
        return self._call(f"/assets/{asset_id}")["asset"]

    def asset_content(self, asset_id):
        import hashlib
        a, data = self.asset(asset_id), self._call(f"/assets/{asset_id}/content", raw=True)
        if hashlib.sha256(data).hexdigest() != a["sha256"]:
            raise DnodeError("The file doesn't match its hash.")
        return data

    def nodes(self):
        return json.loads(self._call("/directory")["directory"])
