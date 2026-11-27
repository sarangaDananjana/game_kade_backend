# API monitoring and precise delivery locations

Open **API monitoring** from Django admin, or go directly to `/admin/monitoring/`. Access requires a superuser account. The time range applies to the whole page. The app filter applies to API requests and address events. New customer progress counts accounts created during the selected range across all apps. The OTP verification step starts recording when this release goes live.

- **New customer progress** shows how many new customers entered a name, verified an OTP, saved a personal address, and placed an order after joining. Counts reflect current saved addresses and recorded orders.
- **OTP send outcomes** distinguish accounts waiting for a name, SMS accepted by the provider, unconfirmed SMS status, provider failures, and admin-only codes. SMS delivery confirmation depends on the provider.
- **Address setup** shows how far customers get and counts each failure separately. Look for denied location access, approximate-only permission, timeouts with or without a weak reading, uncertain or outside-area pins, network failures, and rejected saves. **View address failures** opens recent device events and failed API requests. Counts include retries. Device events require an updated app and an API connection.
- **API requests** includes authentication, delivery coverage, address saves, vendor and product browsing, quotes, checkout, payments, rider and dispatch endpoints, and legacy `/shop/` API routes. Open an endpoint to see HTTP failures, their reasons, response time, and request IDs. For edge rate limits and outages, check the reverse proxy logs.

Monitoring records contain the route template, method, time, HTTP status, response time, request ID, app and build when supplied, and an allowlisted reason. The monitoring table excludes phone numbers, account IDs, OTPs, tokens, coordinates, addresses, and request and response bodies.

## Check recording

Set the dashboard to **All apps and clients** and **Last hour**. Open `/api/orders/delivery-zones/` in another tab and reload the dashboard. A successful check adds one request to **GET /api/orders/delivery-zones/**. Browsers and apps that have yet to send app headers appear under **Other / untagged**. An empty **Address failures** section means no address failures match the current filters.

The API sends `X-Request-ID` when the monitoring record has been saved. If the test request returns HTTP 200 and the count stays at zero, check the web worker log for `API monitoring could not record a request.` and confirm that the web workers and admin use the same migrated database.

## Rollout

1. Deploy the backend first. The repository's Docker Compose web service applies migrations at startup. On other deployments, run `python manage.py migrate` and restart the web workers.
2. Sign and distribute MealDrop `1.2.6` (build `10`) and GameKade `1.2.9` (build `14`) using their existing application IDs and release signing keys. The apps use the new backend coverage endpoint during address setup.
3. Schedule `python manage.py prune_api_monitoring` daily on the backend. With the repository's Docker Compose setup, run `docker compose exec -T web python manage.py prune_api_monitoring` from the deployment directory. This removes records older than seven days.

At an entrance in the delivery area, choose **Precise** and **While using the app** when Android prompts, then check the map and save the address. In app settings, check **Permissions → Location → Use precise location** if the phone was previously set to Approximate. The apps accept fresh readings with reported accuracy of 30 metres or better. If a reading falls just outside the boundary and its accuracy radius reaches the delivery area, the app asks for a clearer reading. Address saves and checkout still validate against the active Matara polygon.
