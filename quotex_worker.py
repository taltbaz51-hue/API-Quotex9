"""One process = one subscriber = one Quotex login. pyquotex state is never shared."""
import asyncio, builtins, inspect, json, os, queue, sys, threading

OUT = os.fdopen(os.dup(1), "w", encoding="utf8")
os.dup2(2, 1)  # library prints go to the log, never into the protocol
PINS, lock, client = queue.Queue(), threading.Lock(), None


def send(msg):
    with lock:
        OUT.write(json.dumps(msg, default=str) + "\n")
        OUT.flush()


def ask_pin(*_args):  # pyquotex asks for the 2FA code through input()
    send({"need_pin": True})
    return PINS.get(timeout=170)


async def w(value):
    return await value if inspect.isawaitable(value) else value


async def handle(method, a):
    global client
    if method == "connect":
        from curl_cffi.requests import Response
        if not hasattr(Response, "reason_phrase"):
            Response.reason_phrase = property(lambda r: f"HTTP {r.status_code}")
        from pyquotex.stable_api import Quotex
        new = Quotex(email=a[0], password=a[1], lang="en")
        ok, reason = await w(new.connect())
        if not ok:
            raise RuntimeError(f"فشل دخول Quotex: {reason}")
        client = new
        return True
    if client is None:
        raise RuntimeError("Quotex غير متصل")
    if method == "server_time":
        try:
            return float(await w(client.get_server_time()))
        except Exception:
            return float(await w(client.api.timesync.server_timestamp))
    return await w(getattr(client, method)(*a))


async def run(req):
    try:
        send({"id": req["id"], "ok": True, "result": await handle(req["method"], req["args"])})
    except BaseException as exc:
        send({"id": req["id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})


async def main():
    loop, inbox = asyncio.get_running_loop(), asyncio.Queue()

    def read():  # a thread, so a PIN can arrive while connect() is blocked in input()
        for line in sys.stdin:
            msg = json.loads(line)
            if "pin" in msg:
                PINS.put(msg["pin"])
            else:
                loop.call_soon_threadsafe(inbox.put_nowait, msg)
        os._exit(0)  # server went away

    builtins.input = ask_pin
    threading.Thread(target=read, daemon=True).start()
    tasks = set()
    while True:
        task = asyncio.create_task(run(await inbox.get()))
        tasks.add(task)
        task.add_done_callback(tasks.discard)


if __name__ == "__main__":
    asyncio.run(main())
