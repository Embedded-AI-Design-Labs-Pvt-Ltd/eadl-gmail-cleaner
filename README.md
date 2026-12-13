# EADL AI Gmail Cleaner

Free desktop app from [Embedded AI Design Labs Pvt Ltd](https://www.embedailabs.com). Download it, install it, enter your Gmail address, and scan. Then keep a compressed copy on this computer, copy that file into the free demo cloud, or move suggested mail to Gmail Trash.

There is no charge for the app, the scan, the local archive, or the demo cloud trial. Google asks for the password on Google's own page. This app never asks for it and never stores it.

## Download and run

1. On this page, choose **Code**, then **Download ZIP**, and unzip the folder.
2. Double-click `setup.bat`. Wait until the window says the installer is ready.
3. Open `dist\EADL-Gmail-Cleaner-2.0.0-Setup.exe`.
4. Finish the installer and leave **Open EADL AI Gmail Cleaner** checked.
5. The next time, open **EADL Gmail Cleaner** from the desktop or the Start menu.

## What you can do in a few minutes

1. Open **EADL Gmail Cleaner**.
2. Enter your Gmail address and choose **Continue with Google**.
3. Scan the mailbox. Category counts and sizes appear without downloading every message.
4. Check three choices:
   - **Local move** — save a large attachment as a compressed file on this computer. Gmail is not changed.
   - **Cloud move** — copy that file into the demo cloud. The trial is 0.00 USD for 1 GB and stays on this computer. No card is charged.
   - **Trash** — move suggested spam, promotions, social, and forums mail to Gmail Trash.

Starred, important, primary, purchases, and updates stay where they are.

## Restore after cleanup

Mail moved to Trash is not wiped immediately. Gmail keeps Trash for about 30 days, and you can put those messages back from Gmail during that time.

To remove mail that is already in Trash, open Cleanup, choose Trash, select the messages, and choose **Permanently delete selected**. The app asks Yes or No. Yes deletes those messages forever. No leaves them in Trash. One click and Move to Trash do not do this.

The compressed copy is separate from Trash. It stays on this computer until you remove the file, so you can restore it days or months later. The demo cloud copy is the same kind of compressed file, kept for the trial on this computer.

## Snapshots

Dashboard after a scan. Storage, scanned mail, and the free trial are on one screen.

![Dashboard after a scan](docs/screenshots/dashboard.png)

Category scanner. Smaller rows are exact sizes. Larger rows are estimates from a sample of recent messages, marked with ~.

![Email category scanner](docs/screenshots/scanner.png)

A compressed file saved on this computer. The mailbox was not changed.

![Local compressed archive](docs/screenshots/local-archive.png)

The same file copied into the free demo cloud.

![Demo cloud archive](docs/screenshots/cloud-archive.png)

## Daily use, at no cost

- See how much of the Google account storage is in use, and how much suggested mail could free.
- Find large messages and large attachments without a full mailbox download.
- Keep a verified compressed copy before you move anything.
- Clean suggested mail with one confirmation. The app moves it to Trash and can keep the compressed copy.
- Nothing in this flow charges a card.

## Run it

After the ZIP is unzipped, `setup.bat` is the first step. When it finishes, run the installer it built:

`dist\EADL-Gmail-Cleaner-2.0.0-Setup.exe`

Leave **Open EADL AI Gmail Cleaner** checked on the last page. The desktop and Start menu shortcut is **EADL Gmail Cleaner**.

To open the app from the unzipped folder without the installer, after `setup.bat` has finished:

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m eadl_gmail_cleaner
```

The public Google client id ships with the app. The client secret is not in this repository. On Windows it belongs in Credential Manager, not in the source tree.

## Layout

- `src/eadl_gmail_cleaner` — desktop application
- `backend/eadl_backend` — API used when a hosted archive is configured
- `docs/` — guides, security notes, and the screenshots above
- `tests/` — automated tests with stand-in Google, storage, and billing services

<p>
© 2026<br>
Confidential<br>
Embedded AI Design Labs Pvt Ltd<br>
Author - Muhammad Samiullah<br>
<a href="mailto:info@embedailabs.com">info@embedailabs.com</a><br>
<a href="https://www.embedailabs.com">https://www.embedailabs.com</a>
</p>
