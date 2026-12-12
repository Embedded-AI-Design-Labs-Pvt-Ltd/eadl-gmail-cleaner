"""Least-privilege Google scopes.

The first sign-in asks only for identity and Gmail modify (read, label, trash).
Storage quota and email import are requested later, and only if the user opens
those features.
"""

OPENID = "openid"
EMAIL = "https://www.googleapis.com/auth/userinfo.email"
GMAIL_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
DRIVE_METADATA = "https://www.googleapis.com/auth/drive.metadata.readonly"
GMAIL_INSERT = "https://www.googleapis.com/auth/gmail.insert"

DEFAULT_SCOPES = (OPENID, EMAIL, GMAIL_MODIFY)

GMAIL_ACCESS_REQUIRED = (
    'Google did not allow Gmail access. Sign in again and leave '
    '"Read, compose, and send emails from your Gmail account" turned on.'
)


def has_gmail_modify(scopes) -> bool:
    return any("gmail.modify" in str(item) for item in (scopes or []))
STORAGE_SCOPES = (DRIVE_METADATA,)
RESTORE_EMAIL_SCOPES = (GMAIL_INSERT,)

# Permanent delete and full mailbox control are intentionally absent.
FORBIDDEN_SCOPES = (
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.readonly",
)


def scopes_for(purpose: str = "connect") -> list[str]:
    if purpose == "connect":
        return list(DEFAULT_SCOPES)
    if purpose == "storage":
        return list(DEFAULT_SCOPES + STORAGE_SCOPES)
    if purpose == "restore_email":
        return list(DEFAULT_SCOPES + RESTORE_EMAIL_SCOPES)
    raise ValueError(f"Unknown OAuth purpose: {purpose}")
