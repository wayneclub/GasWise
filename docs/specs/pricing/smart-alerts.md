# Smart Alerts & Price Watches

> Status: current. Last updated: 2026-12-15.

Smart Alerts provides Web Push notifications and in-app alert inbox delivery for watched stations and refueling need states. All endpoints require GasWise Bearer authentication and are implemented in `backend/gaswise/api/alerts.py` and `backend/gaswise/modules/alerts/application/alerts.py`.

## Availability & Configuration

- `POST /v1/alerts/config` returns `{ "enabled": bool, "vapid_public_key": str | null }`.
- When Smart Alerts is not configured (`services.alerts is None`), operational endpoints return `503 smart_alerts_unavailable`.

## Installation Lifecycle & Authentication

- `POST /v1/alerts/installations` registers a Web Push subscription (`subscription`, `timezone`, `locale`) and returns `installation_id` and `installation_token`.
- Subsequent installation-scoped calls require matching `installation_id` + `installation_token`; invalid credentials return `404 alert_installation_not_found`.
- `POST /v1/alerts/need-state` updates the client's refueling need state (`state`, `confidence`, `ttl_hours`).
- `POST /v1/alerts/test` queues a localized test notification (`status: "queued"`).
- `POST /v1/alerts/disable` disables the installation (`status: "disabled"`).

## Station Watches & Inbox

- `POST /v1/alerts/watches` adds or removes a station price watch (`enabled: true` → `status: "watched"`, `enabled: false` → `status: "removed"`). Exceeding the per-installation watch limit returns `409 alert_watch_limit`.
- `POST /v1/alerts/inbox` returns `{ "items": [...] }` for the installation.
