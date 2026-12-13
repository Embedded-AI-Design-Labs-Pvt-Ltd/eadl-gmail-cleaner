# Implementation status

The workspace was empty when this version was built. There was no earlier Gmail cleaner to preserve. Version 2.0.0 was added as a runnable desktop application and API. Version 2.1.0 adds a local date-of-birth and mobile-number step, a dashboard list of up to 10 connected Gmail accounts, and a paged deeper scan of message ids and sizes. Those details are not used to search Google for addresses.

## Done in this tree

- Desktop shell with welcome, Google connect, accounts, dashboard, scanner, large mail, attachments, cleanup confirmation, local archive, cloud archive, restore, storage, subscription, activity, and settings
- Startup block when the public OAuth client, HTTPS API, or a bundled secret is missing
- PKCE sign-in through the API, with refresh tokens kept in an OS credential-store interface
- Up to 10 isolated accounts
- Category scan with one exclusive category per message, pagination, retry, and incremental history merge
- Trash-only cleanup, archive-before-trash when an archive was requested, local checksum archive, and duplicate-restore protection
- Backend for OAuth exchange, chunked upload, tenant isolation, dynamic quotes, mock or unconfigured billing, webhook signatures, and retention
- Automated tests against fake Google, storage, and billing services
- Administrator bootstrap scripts that do not create a service-account key
- Packaging scripts for Windows, macOS, and Linux
- A Windows folder build at `dist/EADL Gmail Cleaner/`. The executable launched and stayed running in a local smoke test. It is not Authenticode-signed
- Inno Setup 6.7.3 is installed with the preprocessor plugin. The compiled installer is `dist/EADL-Gmail-Cleaner-2.0.0-Setup.exe`

## Usage recorded

On 13 December 2026 one connected mailbox was scanned at 180,305 messages, with Google storage shown as 8.3 GB of 16.1 GB and an inbox of about 8.57 GB. After the folder contents were erased, the app stored 0 messages and 1.88 GB of 16.1 GB still in use (1,879,580,447 of 16,106,127,360 bytes). The advantage is about 6.4 GB less Google storage in use. The folders were kept. The remaining 1.88 GB is other data in the Google account, not mail left in those folders.

## Still to do

- Rebuild and sign the Windows installer so a new download includes the folder-erase progress, the scan percent, and the size-impact report. The installer in `dist` is the earlier 2.1.0 build
- Run a fresh scan after an erase so every category row, including Primary, is rewritten from Gmail instead of an older estimate

- Google has not verified an EADL OAuth client as part of this repository
- No production bucket, database, or payment provider is connected
- The example price catalog has null cloud prices, so live quotes stay unavailable until an administrator fills them
- macOS and Linux installers must be built on those operating systems. This workspace is Windows, so those binaries were not produced here
- The Windows setup wizard is compiled. It still needs an Authenticode signature before a public release
- Automatic signed updates are specified in the release checklist and are not a running update service yet
- Mobile version 3 is a proposal only

## Tests

On 12 December 2026, `python -m pytest` in this workspace reported 29 passed. That run used fake Google, storage, and billing services. It does not mean a live Google consent screen, a production bucket, or a bank charge succeeded.
