# Release checklist — desktop version 2.0.0

Use this before a public installer. Checking a box in this file does not mean the step has been done.

## Product

- [ ] `packaged_public_config.json` contains the public OAuth client id and the HTTPS API address
- [ ] A scan of the build tree finds no `credentials.json`, service-account JSON, or private key
- [ ] `pytest` passes on the release commit
- [ ] The first-run screen shows the privacy notice
- [ ] A real Google consent screen was completed on a test mailbox that is not a customer mailbox
- [ ] Trash was verified on that test mailbox. Permanent delete was tried only from Trash, and No left those messages in Trash
- [ ] An archive checksum mismatch blocks Trash
- [ ] Removing one of two test accounts leaves the other account's scan in place

## Google and cloud

- [ ] OAuth consent brand and scopes are verified for the publisher project
- [ ] The client secret, JWT secret, and webhook secret are in Secret Manager
- [ ] The bucket blocks public access and the runtime identity has no downloadable key
- [ ] Database backups and access logs are enabled
- [ ] The price catalog was filled from a current GCP billing export, not from a guessed price
- [ ] A signed payment webhook was rehearsed for success, failure, refund, and cancel
- [ ] Expired subscriptions still allow export and do not delete objects early

## Installers

- [ ] Windows build is Authenticode-signed and the Inno Setup installer includes an uninstaller
- [ ] macOS build is signed and notarized for both Intel and Apple Silicon, or shipped as separate slices
- [ ] Linux build is an AppImage or DEB with a desktop entry
- [ ] Version 2.0.0 is visible in the window title
- [ ] Update packages are signed. The app does not yet download updates by itself; publish that mechanism with the signed feed before telling customers updates are automatic
- [ ] License and privacy notice are included next to the installer

## Not in this release

- [ ] Mobile version 3 remains a proposal
- [ ] Do not advertise live cloud archive or live billing until the boxes above are checked against the real services
