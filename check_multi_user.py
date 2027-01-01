"""Runs the real bridge + worker processes against a fake pyquotex. python check_multi_user.py"""
import asyncio, os, sys, tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp())
for pkg in ("pyquotex", "curl_cffi"):
    (tmp / pkg).mkdir(); (tmp / pkg / "__init__.py").write_text("")
(tmp / "curl_cffi" / "requests.py").write_text("class Response: pass\n")
(tmp / "pyquotex" / "stable_api.py").write_text('''
EMAIL = None  # module global, shared like a badly behaved library
class Quotex:
    def __init__(self, email, password, lang): global EMAIL; EMAIL = self.email = email
    async def connect(self):
        if self.email.startswith("pin") and input("code: ") != "123456": return False, "bad pin"
        return True, "ok"
    async def change_account(self, mode): pass
    async def get_balance(self): return EMAIL
    async def buy(self, amount, pair, side, duration): return True, {"id": EMAIL}
''')
sys.path.insert(0, str(tmp))
os.environ.update(SHIBL_QUOTEX_MODE="pyquotex", SHIBL_DATA_DIR=str(tmp / "data"))
import quotex_client as qc
from user_state import PerUser, current_uid


async def main():
    assert (await qc.connect_account(1, "PRACTICE", "a@x", "p"))[0]
    assert (await qc.connect_account(2, "PRACTICE", "b@x", "p"))[0]
    assert (await qc.get_account(1))["balance"] == "a@x"
    assert (await qc.get_account(2))["balance"] == "b@x"
    assert (await qc.place_order(1, "EURUSD", "call", 5, 60))["id"] == "a@x"
    assert await qc.connect_account(3, "PRACTICE", "pin@x", "p") == (False, "PIN_REQUIRED")
    assert (await qc.submit_pin(3, "123456"))[0]
    await qc.close_client(1)
    assert not qc.connection_status(1)["connected"] and qc.connection_status(2)["connected"]
    try:
        await qc.get_account(1); raise AssertionError("closed session answered")
    except RuntimeError:
        pass
    await qc.close_all()
    state = PerUser()
    try:
        state["x"] = 1; raise AssertionError("state without user")
    except LookupError:
        pass
    current_uid.set(1); state["x"] = 1; current_uid.set(2); assert "x" not in state
    print("ALL PASSED")

asyncio.run(main())
