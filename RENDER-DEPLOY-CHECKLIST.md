# Render deployment checklist — SHIBL web/API

## What this configuration deploys
- One Python FastAPI web service (`main:app`).
- Web interface at `/` and health endpoint at `/health`.
- Lion emblem at `/shibl-lion-emblem.png`.
- Unified owner/subscriber activation API and private owner controls.

## Before deploy
1. Confirm the intended GitHub repository and `main` branch contain the complete project.
2. Create/update the Render Blueprint from `render.yaml`.
3. Set `SHIBL_OWNER_PIN` manually in Render Environment to a private value of at least 16 characters. Never commit it.
4. Keep generated `SHIBL_ADMIN_KEY` and `SHIBL_BRIDGE_KEY` private.
5. Understand that this configuration uses a Free web service and local data directory; persistent subscription data is not guaranteed across restarts/redeploys. Use durable storage before real subscriber use.

## After deploy
1. Open `/health` and require `ok: true`.
2. Open the root page and confirm the entry gate appears before SHIBL.
3. On the owner's phone, enter the owner PIN once and confirm the owner panel opens.
4. Create a short-lived test subscription key, activate it on a separate test device, and confirm it cannot be claimed by another device.
5. Verify revoke/expiry behavior before inviting subscribers.

## Known limits
- This deployment does not provision a remote Chromium service.
- Quotex account balance synchronization, verified candles, asset switching, and real order execution are not verified by this build. Do not advertise them as working.
- Android APK build must be completed and tested separately through GitHub Actions or Android SDK/Gradle.

## Quotex limitations
- The embedded Android Quotex window is a user-operated browser view with a local capture/diagnostic feature. This release does not parse captured messages into trusted prices or balances and does not forward them as a verified market feed.
- Do not add Quotex email/password secrets to Render for this release.
- Account synchronization and order execution are not verified; trading remains locked/read-only.
