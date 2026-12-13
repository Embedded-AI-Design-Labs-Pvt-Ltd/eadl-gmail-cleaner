# Privacy

The notice shown in the application is `src/eadl_gmail_cleaner/resources/privacy_notice.txt`. It is the customer-facing text. This page is the same policy for reviewers.

EADL AI Gmail Cleaner, version 2.1.0, is published by Embedded AI Design Labs Pvt Ltd (https://www.embedailabs.com).

The date of birth and mobile number are stored on this computer so the dashboard can show the Gmail accounts signed in here. They are not sent to Google to look up other addresses.

The address typed into the app is a Google login hint. The Gmail password is entered on Google's site and is not collected, transmitted, or stored by EADL.

The first consent asks for OpenID, email, and `gmail.modify`. Drive metadata and Gmail insert are separate later prompts. Permanent delete asks for full Gmail access only when the user chooses Permanently delete selected.

Scans store sender, subject, date, labels, size, and attachment names on the device, in a directory for that account. Message bodies are not sent to EADL as part of a scan. An attachment is uploaded only after the person confirms a local archive or a cloud archive.

Cloud copies sit in a private EADL bucket. They are not Google Drive files and do not increase Google One quota. Checksums are verified before the app will offer to move the related Gmail message to Trash. Declining leaves Gmail unchanged.

Paid storage shows the amount, currency, period, capacity, and renewal before consent. Failed or expired payment stops new uploads and keeps existing archives until the retention period and a second deletion confirmation.

A person can remove an account from the device, export cloud metadata, restore a verified file, or request cloud deletion. One connected account cannot read another's token, scan, or archive.

The application does not sell mailbox contents.
