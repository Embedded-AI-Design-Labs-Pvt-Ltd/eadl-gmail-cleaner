# Architecture — EADL AI Gmail Cleaner 2.0

Version 2 is a desktop application plus a small HTTPS API. Mobile is a separate version 3 proposal in `docs/MOBILE_V3.md`.

```mermaid
flowchart LR
  User[Customer] --> Desktop[Desktop app]
  Desktop --> Browser[System browser]
  Browser --> Google[Google OAuth]
  Google --> Desktop
  Desktop --> Keychain[OS credential store]
  Desktop --> Gmail[Gmail API]
  Desktop --> Drive[Drive about API]
  Desktop --> API[EADL HTTPS API]
  API --> Secret[Secret Manager]
  API --> DB[(Tenant database)]
  API --> GCS[Private Cloud Storage]
  API --> Pay[Payment provider]
```

## Desktop

The PySide6 shell calls `Controller`. The controller owns accounts, scans, trash, local archives, and calls to the API. It does not contain a GCP service-account key.

OAuth uses PKCE and a loopback redirect on `127.0.0.1`. The authorization code is exchanged by the API, which holds the client secret. The refresh token is stored with the `keyring` library, which uses Windows Credential Manager, macOS Keychain, or Linux Secret Service. The account registry file stores email addresses and scan cursors only.

Each account is stored under a SHA-256 directory name. Cleanup accepts only message ids from that account's last scan. Trash is the only Gmail mutation used for cleanup. `users.messages.delete` is not implemented.

## API

FastAPI routes under `/v1` issue a short HMAC session after Google sign-in. The database does not store refresh tokens. Archive rows are always filtered by the session user id. Uploads are chunked, resumed from the stored offset, and accepted only after the SHA-256 matches. A missing payment provider returns HTTP 503. An inactive subscription returns HTTP 402 and leaves existing objects in place.

Google Cloud Storage is a separate driver that uses the runtime identity. Tests use an in-memory driver. The desktop app never talks to GCS directly.

## Pricing

`quote_price` adds the administrator's storage cost, operation cost, egress estimate, support allocation, and the configured EADL margin. It then grosses up payment fees and tax. If any catalog number is missing, the quote is refused. The example catalog ships with null cloud prices on purpose.

## Storage figures

Drive `about.get` supplies the Google account quota and Drive usage. Gmail and Photos are marked unavailable rather than estimated. The product text states that an EADL cloud copy does not increase Google One quota.
