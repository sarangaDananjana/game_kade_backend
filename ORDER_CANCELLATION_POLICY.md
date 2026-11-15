# Customer cancellation and outstanding payments

Pending orders can be cancelled freely. Once an order is Preparing or Out for Delivery, a customer cancellation requires the complete `total_amount`, including delivery. A verified customer no-show or refused meal also creates this full charge. Operational cancellations by the kitchen or delivery team do not charge the customer.

An unpaid charge restricts customer app APIs and new checkout. Login, viewing the account balance, checking payment status and contacting support remain available. The Android app replaces customer screens and navigation with the recovery screen. It starts in Sinhala and also offers English and Tamil. Customers call **0721992125** to arrange payment; authorized staff confirms receipt.

## Deployment

Deploy the backend and run:

```sh
python manage.py migrate
python manage.py check
```

The new migration is `orders.0010_order_cancellation_reason_order_cancelled_at_and_more`. Then distribute MealDrop 1.2.5 (version code 9). Every checkout must now include the current policy acknowledgement, so distribute the backend and customer app together and update the download/app-version settings after a signed release is available.

Existing cancelled orders are not automatically charged because their cause and previous stage are unknown. Staff may record a verified historical no-show using the action below. Existing active orders follow the new cancellation rule.

## Staff workflow

1. Open **Orders → Orders** in Django admin. For an unanswered customer or refused meal, select the order and use **Record unpaid customer no-show / unanswered calls** or **Record unpaid refused meal**. An order still Pending cannot be marked as a no-show. **Record customer cancellation** charges from Preparing onward; **Cancel for kitchen / delivery reasons** leaves the customer free of a charge.
2. Open **Orders → Customer outstanding payments**. Search by the customer's phone number and check the order(s) and balance.
3. After receiving the full payment, select the paid records and run **Confirm full payment received for selected orders**. The action records the confirming staff member and time. Accounts reopen when every outstanding record is settled; the customer can use **Check payment status** or reopen the app.

Superusers and the `admin` role can confirm payment. Other staff need `orders.settle_orderpaymentdue` and permission to view the payment records. Ordinary customers and riders cannot settle their own balances. API settlement requires an amount matching the full order charge and a receipt/reference note. Partial amounts leave the account restricted.

The user list displays the outstanding balance and restriction. These are derived from unpaid records; changing `is_active` is not the payment-recovery workflow. Financial records and their associated orders/accounts are protected from deletion. Account closing with payment history is handled through support.

## API

Each new order includes an acknowledgement of the notice shown for that order:

```json
{
  "vendor": 1,
  "location": 42,
  "items": [{"product": 1, "quantity": 1}],
  "expected_total_amount": "550.00",
  "policy_version": "2026-11-15",
  "policy_language": "si"
}
```

Supported languages are `si`, `en`, `ta`. The backend stores the policy version, language and server acceptance time for each kitchen's order. Missing or stale acknowledgements are rejected. The app resets agreement when the basket, address or total changes.

Customer cancellation:

```http
PATCH /api/orders/1042/
Content-Type: application/json

{"status":"cancelled","expected_status":"preparing","accept_charge":true}
```

For Pending orders, send `expected_status: "pending"` and `accept_charge: false`. A stale Pending cancellation or an unconfirmed chargeable cancellation returns HTTP 409 with `code: "cancellation_status_changed"`; it does not cancel or charge the order. Refresh the order and show the full-payment warning before retrying. A delivered order cannot be cancelled. Cancellation returns the updated order with `account_status`.

An assigned rider can record a no-show through the shared order API:

```http
PATCH /api/orders/rider/orders/1042/
Content-Type: application/json

{"status":"cancelled","reason":"no_show","details":"No answer at the entrance after repeated calls"}
```

`reason` also accepts `refused_delivery`. Pickup must be confirmed first. The compatible `/shop/rider/orders/{id}/` path has the same behavior. Session-based riders may use `/api/riders/sessions/{session_id}/orders/{order_id}/failed/` with `reason` as the details and `customer_reason: "no_show"` or `"refused_delivery"`. An ordinary operational failure without `customer_reason` remains reschedulable and does not charge the customer. Cancelled meals leave the delivery run without a rider-cancellation penalty.

`GET /api/auth/account-status/` remains available to blocked customers:

```json
{
  "ordering_blocked": true,
  "outstanding_amount": "550.00",
  "currency": "LKR",
  "support_phone": "0721992125",
  "message": "Call 0721992125 and settle your outstanding payment. Until your payment is confirmed, your ordering is blocked.",
  "outstanding_orders": [{"payment_id": 1, "order_id": 1042, "amount": "550.00", "reason": "customer_cancelled", "created_at": "2026-11-15T18:00:00+05:30"}]
}
```

Login and profile responses include the same object under `account_status`. Restricted customer APIs return HTTP 403, `code: "account_blocked"`, the support message, and this object. Responses preserve JSON booleans and IDs. Account status responses have `Cache-Control: no-store`.

Authorized settlement:

```http
POST /api/orders/outstanding-payments/1/settle/
Content-Type: application/json

{"amount":"550.00","note":"Cash received, receipt 1042"}
```

Settlement returns the payment ID, order ID, paid amount, settlement time and resulting account status. Repeated cancellation and settlement requests do not duplicate charges or replace the original payment confirmation. Checkout, cancellation and settlement share a user-row lock; linked rider sessions are locked before orders.

## Verification

Use the isolated GIS settings or the deployment environment:

```sh
python manage.py test orders riders users --settings=food_delivery.test_settings
python manage.py makemigrations --check --dry-run --settings=food_delivery.test_settings
```

No production accounts, balances or database migrations are changed by the local verification.
