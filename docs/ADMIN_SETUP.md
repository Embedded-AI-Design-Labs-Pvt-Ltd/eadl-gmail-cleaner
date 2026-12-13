# Administrator setup

Customers never do these steps. Complete them once for Embedded AI Design Labs, then ship a desktop build that contains only the public OAuth client id and the HTTPS API address.

## Accounts and approvals EADL must obtain

| Item | Where it lives | Shipped to customers |
| --- | --- | --- |
| Google Cloud project | Google Cloud Console | No |
| OAuth consent screen, brand, and restricted-scope verification | Google Auth Platform | No |
| Desktop OAuth client id | Public config baked into the installer | Yes, the client id only |
| OAuth client secret | Secret Manager, `EADL_OAUTH_CLIENT_SECRET` | No |
| Scopes: openid, email, gmail.modify | First sign-in | Requested from the user by Google |
| Optional scope: drive.metadata.readonly | Storage screen only | Requested only if the user opens it |
| Optional scope: gmail.insert | Not in the default sign-in | Requested only for email restore |
| Private GCS bucket, public access prevention, uniform access | `deploy/admin/bootstrap.ps1` | No |
| Runtime service account, no JSON key | Attached to Cloud Run | No |
| JWT signing secret, at least 32 characters | `EADL_JWT_SECRET` | No |
| Webhook signing secret | `EADL_WEBHOOK_SECRET` | No |
| Database URL | `EADL_DATABASE_URL` | No |
| Price catalog filled from current GCP billing | `EADL_PRICE_CATALOG` | No |
| Payment provider account and webhook URL | Provider dashboard | No |
| Windows Authenticode, Apple Developer ID, Linux release signing | Release pipeline | The signature, not the private key |
| API hostname and TLS certificate | Public `api_base_url` | The HTTPS address only |

`deploy/admin/price_catalog.example.json` leaves cloud prices null. Publishing it unchanged makes `/v1/billing/quote` return HTTP 409. Set `target_net_margin` to `1.00` when the business target is one US dollar of net margin per paying user per cycle. That margin is not a Google price.

## Bootstrap

On an administrator workstation that already has `gcloud` access to the EADL project:

```powershell
$env:EADL_GCP_PROJECT = "your-project"
$env:EADL_GCS_BUCKET = "your-private-bucket"
.\deploy\admin\bootstrap.ps1
```

The script enables the APIs, creates a private bucket, and creates a runtime service account. It does not run `gcloud iam service-accounts keys create`.

Apply the schema with the database URL in the environment:

```powershell
$env:PYTHONPATH = "src;backend"
$env:EADL_DATABASE_URL = "postgresql+psycopg://..."
.\.venv\Scripts\python.exe -m eadl_backend.migrate
```

`backend/migrations/001_init.sql` is the reviewed table list. The migrate command creates the same tables through SQLAlchemy. Refresh tokens are not a column.

## Desktop release config

Replace the empty values in `src/eadl_gmail_cleaner/resources/packaged_public_config.json` at build time:

```json
{
  "oauth_client_id": "the-public-desktop-client-id.apps.googleusercontent.com",
  "api_base_url": "https://api.embedailabs.com"
}
```

Do not put the client secret, a service-account file, or a `.pem` next to the app. Startup scans the application directory and blocks launch if it finds them.

## API process

Set the secrets in the host environment and run:

```text
uvicorn eadl_backend.main:app --host 0.0.0.0 --port 8080
```

`GET /v1/health` reports whether OAuth and billing are configured. It does not return secret values.

The container file is `deploy/docker/Dockerfile`. It installs the API dependencies, runs as a non-root user, and does not copy a key into the image.

Run the API and its database on an administrator machine:

```powershell
$env:EADL_JWT_SECRET = "a-local-secret-at-least-32-characters"
docker compose -f deploy/docker/docker-compose.yml up --build
```

Leave `EADL_GCS_BUCKET` empty for that local run. The API then keeps uploads in memory. Set `EADL_GCS_BUCKET` only when the process already has Application Default Credentials for the runtime service account. Do not mount a JSON key.

Jenkins reads `Jenkinsfile`. Every build runs the tests and builds the API image. The Cloud Run deploy stage runs only on `main`, and only when the agent already has `EADL_GCP_PROJECT` and `EADL_GCS_BUCKET`. The image is pushed to Artifact Registry and Cloud Run uses the runtime service account. Secrets are read from Secret Manager names `eadl-jwt-secret`, `eadl-oauth-client-secret`, `eadl-webhook-secret`, and `eadl-database-url`. The job does not contain those values.

Give Cloud Run the runtime service account. Do not copy a key into the image.

## Billing

Leave `EADL_BILLING_MODE` unset in production until a provider is connected. Checkout then returns HTTP 503 and does not charge anyone. `EADL_ALLOW_MOCK_BILLING=1` is for automated tests only.

Point the provider webhook at `POST /v1/billing/webhook` and sign the raw body with `t=<unix>,v1=<hex hmac sha256 of timestamp.body>` using `EADL_WEBHOOK_SECRET`. Events are applied once. `payment_failed`, `refund`, and `cancelled` do not delete objects. New uploads stop when the entitlement is inactive or the period has ended. Account closure requires the phrase `DELETE MY CLOUD ARCHIVE`, then a second confirmation after `EADL_RETENTION_DAYS` (default 30).
