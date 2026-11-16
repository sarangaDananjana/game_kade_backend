# Legacy app retirement API

The existing Game Kade package (`com.fission.GameKade`) can warn users about retirement or block entry and direct them to the new MealDrop app. This is a separate setting from ordinary app updates. The original `/api/auth/app-version/` endpoint and `AppVersion` records retain their existing behavior.

## Deploy

Deploy the updated backend source and apply the new migration before configuring the notices:

```sh
python manage.py migrate
```

Migration `users.0005_legacyappversion` creates the separate table. It does not insert a notice or change existing records. Restart the backend after deploying. Distribute the Android build containing this guard; earlier Android builds do not call the new endpoint.

## Configure in Django admin

Open **Users → Legacy app versions**. Each record contains a version code and the actual HTTP or HTTPS download link for the new MealDrop app.

| Version code | Behavior |
| --- | --- |
| `1` | Warn that only a few days remain before the legacy app is decommissioned. Show **Download new MealDrop app** and **Ignore and continue**. |
| `0` | State that the legacy app has been retired and can no longer accept orders. Show **Download new MealDrop app** and block entry. |
| Both | Code `0` wins, regardless of creation order. Its own link is returned. |
| No valid record | Normal app behavior. |

Use code `1` during the transition. Add code `0` when the new app is ready to take over. The code values are migration controls; they do not change the installed APK's version code. The table permits one record per code. Removing code `0` leaves code `1` in effect if it exists; removing both explicitly disables the guard after the next successful check.

## API

`GET /api/auth/legacy-app-version/` is public, ignores stale authorization headers, and returns `Cache-Control: no-store`.

With a valid record, HTTP 200 uses the same field names as the normal app-version response:

```json
{
  "version_code": 0,
  "link": "https://play.google.com/store/apps/details?id=com.oneMind.mealdrop"
}
```

The example URL is illustrative. Enter the actual new app listing or download URL in admin. The Android migration button opens that configured URL directly, including its app ID; it does not rewrite it to the old listing. Invalid or blank links are ignored. With no valid record, HTTP 204 has no response body.

The guard covers the whole Android app, including restored navigation. It checks on foregrounding and every minute while open. Ignoring code `1` lasts for the current app session. A subsequent code `0` always blocks access, even after code `1` was ignored. Confirmed notices are cached separately from login preferences, so connection failures and malformed responses cannot clear a known decommissioning notice. A successful HTTP 204 clears the cache. Before any notice has been received, a missing endpoint or connection failure leaves existing app behavior available, matching the ordinary version check.

This change controls access in this legacy Android build. It does not modify checkout rules or the source of the separate new MealDrop app.

## Verification

The migration ran successfully in an isolated test database. All 50 user/authentication tests passed, including ten new tests for selection precedence, public access, required links, database constraints, and independence from ordinary updates. Django system checks and migration consistency checks passed. No production database records or settings were changed.
