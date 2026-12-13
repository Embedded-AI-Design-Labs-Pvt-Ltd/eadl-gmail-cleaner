# User guide — EADL AI Gmail Cleaner 2.1

## Install and open

Use the installer published by Embedded AI Design Labs. You do not install Python, create a Google Cloud project, or download a credentials file.

## First launch

1. Accept the privacy notice.
2. Enter the date of birth and the mobile number registered with the Gmail account. These stay on this computer. They are not used to search Google for other Gmail addresses.
3. Leave the Gmail address blank, or type one address if you want Google to open that account directly.
4. Continue. Google's page lists the Gmail accounts already signed in on this computer. Pick one. The password is typed there, not in EADL.
5. The dashboard lists that account with its message count and storage size. Choose Add Gmail account and pick each remaining mailbox, up to 10. Select one to scan and clean it.

If the publisher sign-in configuration is missing, the app explains that an EADL administrator must finish setup. It does not ask you for a password or a credentials file.

## Accounts

The dashboard lists up to 10 Gmail accounts signed in on this computer. Opening the dashboard reads each account's message count and Google storage size. Add Gmail account opens Google's account list so you can pick another mailbox. Use selected Gmail makes that account the one the rest of the app uses. Deeper scan selected opens message ids and sizes for that account.

The Accounts screen can add, switch, reconnect, or remove an account. The limit is 10. Removing an account deletes its saved sign-in token from this device. It does not delete the Gmail mailbox.

## Scan

Scanner reads message metadata and groups each message into one category: Trash, Spam, Purchases, Forums, Social, Updates, Promotions, or Primary. Deeper scan lists message ids and sizes one page at a time. Select rows and choose Clean selected to review them before anything moves to Trash. Age, unread state, size, and duplicates are shown as separate filters because one message can match more than one of those. The savings figure counts spam, promotions, social, and forums messages that are not starred and not marked important. Large mail is not cleaned just because it is large.

On Large emails:

1. Select the rows, or choose Select all.
2. Move selected to Trash. Then open Cleanup, choose Trash, and choose Permanently delete selected.
3. Or choose Delete selected without Trash. That asks Yes or No. Yes removes those large emails immediately. They do not go to Trash.

## Review and cleanup

Large emails and attachments start unchecked. Cleanup shows a count and size, then asks you to choose Yes or No. Yes moves the selected messages to Gmail Trash. If you asked for an archive first, Trash is blocked until that archive is stored and its checksum matches.

Open Trash on the Cleanup page to permanently delete mail that is already in Trash. That button asks Yes or No. Yes deletes the selected Trash messages forever. No leaves them in Trash. Move to Trash does not do this.

## Archive and restore

Local archive saves the attachment on this computer after you confirm it. The original Gmail message stays put. Restore writes the file to a folder you choose and refuses a second restore unless you explicitly allow it.

Gmail cannot put a message back with its original message id. Labels and threads may differ if email restore is added later. That extra permission is not part of the first sign-in.

Cloud archive is optional. The price, currency, period, capacity, and renewal date come from the EADL billing service. You must tick the consent box before payment. Nothing is uploaded before a separate confirmation, and uploads stop when the subscription is not active or the allocation is full. Existing cloud files remain available to download during the published retention period.

## Google storage

The Storage screen shows the Google account total and Drive usage when you grant the separate storage permission. Gmail-only and Photos-only numbers stay labeled unavailable when Google does not return them. A link opens Google's One plans page. Moving a file into EADL cloud storage does not increase your Google quota.

## Free and paid

Free: install, scan, local cleanup, local archive, and basic storage reporting.

Paid: EADL-hosted archive, allocation, cloud download, and subscription status. The amount is shown before you agree to a recurring charge.
