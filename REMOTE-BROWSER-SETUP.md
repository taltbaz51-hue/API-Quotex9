# SHIBL Remote Browser

This release adds a private Chromium browser service and a same-origin proxy under `/browser/`. The browser service is a Render **private service**; it has no public `onrender.com` URL. The SHIBL web service authenticates the owner, proxies HTTP and WebSocket traffic, and embeds the remote desktop in the existing Quotex panel.

## What works

- Chromium starts at `https://quotex.com/` inside a remote Linux browser.
- The owner opens it from the existing Platform panel using **فتح المتصفح البعيد** and the existing Owner Admin Key field.
- The owner signs into Quotex manually in the visible remote browser. Keyboard and pointer events are streamed through the remote desktop.
- The browser profile is stored on the private browser service's persistent `/config` disk. SHIBL does not receive or store the typed Quotex password in its application database.
- The browser route is owner-only and requires a signed, HttpOnly cookie with a 30-minute lifetime. The browser service itself also uses generated HTTP Basic credentials, which are injected only server-to-server.

## Render resources and cost

The Blueprint adds `shibl-browser`, a private Chromium service using the `1c-2g` plan and a 2 GB persistent disk. This is a separate paid resource. Both services intentionally use Render's default region (Oregon) so private service discovery works; do not move only one service to a different region.

When syncing the Blueprint, Render generates `SHIBL_ADMIN_KEY`, `SHIBL_BRIDGE_KEY`, and the browser's `PASSWORD`. The app obtains the browser password through a `fromService` reference; do not copy it into the frontend. The owner uses the generated `SHIBL_ADMIN_KEY` in the existing owner key field.

## Important boundary

The remote desktop is a manually controlled browser. It does **not** inspect the Quotex page, extract account balances, copy cookies into SHIBL, bypass platform bot checks, synthesize hidden human-like activity, or submit trades. The account bridge, verified live market feed, asset switching, and order execution remain disabled until a supported and testable integration exists. A browser being logged in is not proof that SHIBL is connected to the account.

The Chromium service is powerful software with a terminal inside its container. It is therefore private-network-only, owner-only at the SHIBL proxy, and protected by a second generated credential. Do not expose the browser container directly to the public internet. Treat the persistent browser profile as sensitive session data and revoke the Quotex session if the Render service or its access key is ever compromised.

## Local behavior

Without `SHIBL_BROWSER_INTERNAL_URL`, `SHIBL_BROWSER_USER`, `SHIBL_BROWSER_PASSWORD`, and `SHIBL_BRIDGE_KEY`, the remote browser remains disabled and the API reports it as not configured. The normal SHIBL web app and Waker tests continue to run without the browser service.
