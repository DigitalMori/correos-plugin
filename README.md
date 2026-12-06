# Correos

Pre-register Correos (Spain) shipments, print their labels from ZenShop and keep tracking and delivery status in sync. The core is untouched.

## Setup
1. Get API credentials on the Correos Developer portal (client ID and secret) and the client code, contract number and product code from your Correos contract.
2. In the plugin settings enter: API user and password (stored encrypted), environment (`sandbox` or `production`; sandbox is the default), client code, contract number, product code and the sender address.
3. Optional: **Correos API base URL** overrides the host of the environment (HTTPS only).

## API (permission `orders:manage`, under `/api/v1/plugins/correos`)
- `POST /orders/{id}/parcel` pre-registers the shipment, stores the label PDF and tracking number (idempotent) and moves the order to *shipped*.
- `GET /orders/{id}/parcel` carrier, tracking number and URL, status.
- `GET /orders/{id}/label` the label PDF. `DELETE /orders/{id}/parcel` cancels the pre-registration.
- `POST /orders/{id}/parcel/refresh` polls Correos tracking for the latest event; a *delivered* event completes a shipped order.

The order detail has a Shipping label panel (create, download, refresh tracking, cancel), and the "order shipped" email carries the carrier and tracking code (`get_shipment_tracking` hook).

## Pickup points
The plugin answers the core's `get_pickup_points` hook with Correos offices and CityPaq lockers near the customer's postal code (provider id `correos`). When the customer picked one, the pre-registration carries it as `deliveryPoint`. The product code you configured must be a delivery-to-office/locker product, otherwise Correos refuses the label.

## Limits
- Delivery sync is **on demand**: Correos offers no push notification, and there is no background job. Staff press *Refresh tracking*.
- Rates at checkout are **not** part of v1.0.0 (the store's own weight tiers apply).
- Return labels are **not** part of v1.0.0.
- One package per order; no customs declarations (CN22/CN23) for non-EU destinations; no pickup (recogida) ordering; Correos Express is a separate service and is not covered.
- Delivery is detected from the wording of the latest tracking event ("entregado" / "delivered"), not from a fixed code list.
- The OAuth token is requested once per request (no cross-request cache).

## Unverified against live API
The client was tested only with mocked transports. Request and response shapes follow the Correos Developer documentation as best understood, but nothing was run against Correos with real credentials. Confirm with real credentials, and adjust `client.py` / `payload.py` (the only places that know the API) if needed:
- the host names of sandbox and production, and the OAuth token path/grant (`POST /oauth/token`, client credentials with Basic auth);
- the pre-registration path and body (`/preregistration/v1/shipments`, fields such as `customerCode`, `contractNumber`, `productCode`, `sender`, `recipient`, `packages[].weightGrams`, `deliveryPoint`) and the answer (`shipmentCode`, `packages[].trackingNumber`, `packages[].label` as base64 PDF);
- the label, cancel (`DELETE`), tracking (`events[]` with `code`, `description`, `date`) and locator (`/locator/v1/offices`, `offices[]`) endpoints and their fields;
- the tracking URL pattern, and whether your contract's product code accepts the weight and destination;
- whether the account needs a SOAP/XML pre-registration instead of REST (then the client would need replacing).

## Tests
`pytest app/plugins/correos/tests` inside a ZenShop checkout (see `.github/workflows/release.yml` for the exact invocation).
