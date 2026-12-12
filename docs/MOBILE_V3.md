# Mobile version 3 — proposal only

Version 3 is not part of this desktop release and has no mobile code in the repository.

## Recommendation

Ship a native or Flutter client later, against the same `/v1` API. Do not embed a second copy of the pricing or archive rules in the phone if the API already enforces them.

```mermaid
flowchart LR
  Phone[Version 3 app] --> Browser[System browser or platform auth session]
  Browser --> Google[Google OAuth with PKCE]
  Phone --> Store[iOS Keychain or Android Keystore]
  Phone --> API[Existing EADL API]
  API --> GCS[Existing private bucket]
```

## Keep

- The same least-privilege scopes and the same rule that passwords are never entered inside EADL
- Token storage in the platform keystore, not in a file or a webview cookie jar
- Per-account isolation, trash instead of permanent delete, and checksum-before-trash
- Server-side price quotes and signed payment webhooks
- The same statement that EADL storage is not Google One quota

## Change for a phone

- Replace the loopback listener with the platform's recommended OAuth browser session
- Add a push or local notification for the 1 GB threshold instead of a desktop banner
- Offer a share-sheet restore path
- Use the App Store and Play billing rules if the phone sells the same subscription, or deep-link to the existing checkout if store policy allows
- Publish a separate privacy nutrition label; do not reuse the desktop installer text without a mobile review

## Do not do

- Do not put the OAuth client secret or a GCP key in the mobile binary
- Do not scrape the Google login page
- Do not start a mailbox cleanup from a background refresh without the same Yes/No confirmation the desktop uses
