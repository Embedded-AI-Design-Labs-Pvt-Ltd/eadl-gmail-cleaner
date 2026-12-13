# Security

## Identity

The date of birth and mobile number are saved in the local app data folder. They are not sent to Google and they do not look up Gmail addresses. Google collects the password. The desktop code builds an OAuth URL with PKCE, a random state, and a loopback redirect bound to `127.0.0.1`. A mismatched state is rejected. The client secret stays on the API. Tokens are written through the operating system credential store. If that store fails, the app stops. It does not fall back to a plaintext token file.

Logs and the activity history pass through a redaction filter for access tokens, refresh tokens, bearer values, and client secrets.

## Mailbox actions

The Gmail adapter implements list, get, trash, untrash, permanent delete, history, and attachment download. Move to Trash requires an explicit Yes and rejects message ids that were not in that account's scan. Permanent delete is a separate Yes or No, and it refuses any message that is not already in Trash. A requested archive must be checksum-verified before those messages can move to Trash.

## Cloud data

Sessions are HMAC tokens with an expiry. Every archive query includes the user id from that session. Object names are prefixed with the user id. Download and delete check ownership and return not found for another tenant. Delete requires `confirm=true`.

Transport to the API must be HTTPS. Plain HTTP is accepted only for `127.0.0.1` or `localhost` when `EADL_ALLOW_LOCAL_API=1`, which is an administrator development switch.

Local archive directories are restricted to the current user with `icacls` on Windows and mode `0700` elsewhere. Filenames are stripped of directory parts before restore.

## Secrets in the build

Startup refuses to run if `credentials.json`, a service-account file, a `.pem`, or a JSON private key is inside the application directory. The repository `.gitignore` ignores those names. Tests cover the refusal.

## What this document does not claim

This source tree has not been penetration-tested, and Google has not verified the OAuth consent screen as part of this repository. Production use still needs the administrator items in `docs/ADMIN_SETUP.md`, signed installers, and a reviewed payment webhook.
