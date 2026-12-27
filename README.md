# SHIBL Trading 0.3.6 — API-Quotex8

API-Quotex8 web package with a unified owner/subscriber entry gate, a private owner panel, one-time device-bound activation keys, and a locally bundled SHIBL lion emblem for web and Android assets.

Set a private `SHIBL_OWNER_PIN` (16+ characters) in the Render service environment before owner activation. Do not commit secrets. The Render configuration currently uses a free instance with local data storage; persistent subscriber data is not guaranteed.

Subscriber sessions are verified with Bearer auth in the web UI, and the Start control polls the Waker live endpoint in read-only mode. The Waker still refuses to issue signals without a trusted Quotex-matched market feed. Quotex account synchronization and real order execution are not implemented. A new APK has not been built in this environment. See [README_AR.md](README_AR.md) and [RENDER-DEPLOY-CHECKLIST.md](RENDER-DEPLOY-CHECKLIST.md).
