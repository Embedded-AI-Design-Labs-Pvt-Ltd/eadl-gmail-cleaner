# EADL AI Gmail Cleaner

Free desktop app from [Embedded AI Design Labs Pvt Ltd](https://www.embedailabs.com). Download it, install it, enter the date of birth and mobile number registered with the Gmail account, then sign in on Google's page. The dashboard lists up to 10 Gmail accounts connected on this computer. Select one, scan it, and clean it. Then keep a compressed copy on this computer, copy that file into the free demo cloud, or erase the messages in a folder you choose.

There is no charge for the app, the scan, the local archive, or the demo cloud trial. Google asks for the password on Google's own page. This app never asks for it and never stores it.

On 13 December 2026 one mailbox was scanned and then its folder contents were erased. Google storage in use went from **8.3 GB to 1.88 GB** of 16.1 GB. That is **about 6.4 GB** no longer in use. The mailbox message count stored at the end of that erase was **0**. The folders stayed. Only the messages were removed.

## Download and run

1. On this page, choose **Code**, then **Download ZIP**, and unzip the folder.
2. Double-click `setup.bat`. Wait until the window says the installer is ready.
3. Open `dist\EADL-Gmail-Cleaner-2.1.0-Setup.exe`.
4. Finish the installer and leave **Open EADL AI Gmail Cleaner** checked.
5. The next time, open **EADL Gmail Cleaner** from the desktop or the Start menu.
6. Enter the date of birth and the mobile number registered with the Gmail account, then choose **Show my Gmail accounts**.
7. Choose **Add Gmail account**. Leave the address blank and continue. Google's page lists the Gmail accounts already signed in on this computer. Pick one, then repeat for each mailbox, up to 10. The dashboard shows each address, its message count, and its storage size.
8. On the dashboard, select one of those accounts. **Use selected Gmail** continues the usual scan and cleanup. **Deeper scan selected** lists message ids and sizes so you can choose what to clean.

The date of birth and mobile number stay on this computer. Google does not offer a lookup of every Gmail address from those details. The list shows the Gmail accounts you have signed in here.

## What to do

1. Open **EADL Gmail Cleaner**.
2. Enter the date of birth and the mobile number registered with the Gmail account.
3. Choose **Add Gmail account**, leave the address blank, and pick the mailbox on Google's page. Repeat for each mailbox, up to 10.
4. Open **Scanner** and choose **Scan active account**. The bar moves from 0% to 100%. At 100% the report shows each folder's size and a **Size impact** column. A minus means that folder is smaller than the previous scan.
5. To erase a folder's messages, choose the folder and **Permanently delete**, or choose **Erase listed folders**. The app asks Yes or No. Yes removes the messages. The folder stays, and its size becomes 0 at 100%. The messages do not go to Trash and cannot be restored. No leaves them where they are.
6. Choose **Scan active account** again. At 100% the report is the updated size impact.
7. Messages that are still listed can be ticked. **Delete selected** erases only those messages. **Move selected to Trash** can be restored from Gmail for about 30 days. **Move selected to this computer** saves a file and removes the Gmail copy.

One click still moves only suggested spam, promotions, social, and forums mail to Trash. It does not erase starred, important, primary, purchases, or updates. Those folders are erased only when you choose them and answer Yes.

Three other choices stay available:

- **Local move** — save a large attachment as a compressed file on this computer.
- **Cloud move** — copy that file into the demo cloud. The trial is 0.00 USD for 1 GB and stays on this computer. No card is charged.
- **Trash** — move suggested mail to Gmail Trash. Trash is not a permanent delete.

## Usage snapshot after the erase

This is one real mailbox on 13 December 2026. Folder sizes from the scan can overlap, because one message can sit in more than one row. The advantage is the Google storage change, not the sum of the folder rows.

| | Before | After |
| --- | --- | --- |
| Messages in the mailbox | 180,305 | 0 |
| Google storage in use | 8.3 GB of 16.1 GB | 1.88 GB of 16.1 GB |
| Inbox | about 8.57 GB (174,406 messages) | 0 B |
| Unread | about 5.92 GB | 0 B |
| Read | about 1.07 GB | 0 B |
| Updates | about 2.13 GB | 0 B |
| Promotions | about 0.85 GB | 0 B |
| Trash | about 16.5 MB | 0 B |

**Advantage: about 6.4 GB less Google storage in use** (8.3 GB down to 1.88 GB). The 1.88 GB still in use is other data in the Google account. The app recorded 0 messages in that mailbox when the erase finished. The before storage is the amount the dashboard showed that day. The after storage is the reading the app saved at the end of the erase: 1,879,580,447 bytes of a 16,106,127,360 byte quota.

## Restore after cleanup

Mail moved to Trash is not wiped immediately. Gmail keeps Trash for about 30 days, and you can put those messages back from Gmail during that time.

To remove mail that is already in Trash, open Cleanup, choose Trash, select the messages, and choose **Permanently delete selected**. The app asks Yes or No. Yes deletes those messages forever. No leaves them in Trash. One click and Move to Trash do not do this.

Large emails have their own steps. Select the rows, or choose **Select all**. **Move selected to Trash**, then permanently delete them from Cleanup → Trash. Or choose **Delete selected without Trash**. That also asks Yes or No. Yes removes those large emails immediately, without Trash.

The compressed copy is separate from Trash. It stays on this computer until you remove the file, so you can restore it days or months later. The demo cloud copy is the same kind of compressed file, kept for the trial on this computer.

## Snapshots

These pictures are from an earlier screen, before the 13 December cleanup above. The table in **Usage snapshot after the erase** is the later result.

Dashboard after a scan. Storage, scanned mail, and the free trial are on one screen.

![Dashboard after a scan](docs/screenshots/dashboard.png)

Category scanner. Smaller rows are exact sizes. Larger rows are estimates from a sample of recent messages, marked with ~.

![Email category scanner](docs/screenshots/scanner.png)

A compressed file saved on this computer. The mailbox was not changed.

![Local compressed archive](docs/screenshots/local-archive.png)

The same file copied into the free demo cloud.

![Demo cloud archive](docs/screenshots/cloud-archive.png)

## Daily use, at no cost

- See how much of the Google account storage is in use, and how many gigabytes a completed erase removed.
- Find large messages and large attachments without a full mailbox download.
- Keep a verified compressed copy before you move anything.
- Clean suggested mail with one confirmation. The app moves it to Trash and can keep the compressed copy.
- Nothing in this flow charges a card.

## Run it

After the ZIP is unzipped, `setup.bat` is the first step. When it finishes, run the installer it built:

`dist\EADL-Gmail-Cleaner-2.1.0-Setup.exe`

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
