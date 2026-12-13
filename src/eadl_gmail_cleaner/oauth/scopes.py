"""Least-privilege Google scopes.

The first sign-in asks only for identity and Gmail modify (read, label, trash).
Storage quota, email import, and permanent delete are requested later, and only
if the user opens those features.
"""

OPENID = "openid"
EMAIL = "https://www.googleapis.com/auth/userinfo.email"
GMAIL_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
DRIVE_METADATA = "https://www.googleapis.com/auth/drive.metadata.readonly"
GMAIL_INSERT = "https://www.googleapis.com/auth/gmail.insert"
MAIL_SCOPE = "https://mail.google.com/"

DEFAULT_SCOPES = (OPENID, EMAIL, GMAIL_MODIFY)

GMAIL_ACCESS_REQUIRED = (
    'Google did not allow Gmail access. Sign in again and leave '
    '"Read, compose, and send emails from your Gmail account" turned on.'
)
PERMANENT_DELETE_REQUIRED = (
    "Google has not allowed permanent delete yet. Sign in again and allow full "
    "access to this Gmail account. That permission is used only to delete mail that is already in Trash."
)


def has_gmail_modify(scopes) -> bool:
    return any("gmail.modify" in str(item) for item in (scopes or []))


def has_permanent_delete(scopes) -> bool:
    for item in scopes or []:
        if str(item).rstrip("/") == MAIL_SCOPE.rstrip("/"):
            return True
    return False


STORAGE_SCOPES = (DRIVE_METADATA,)
RESTORE_EMAIL_SCOPES = (GMAIL_INSERT,)
PERMANENT_DELETE_SCOPES = (MAIL_SCOPE,)

# Read-only Gmail is not used. Full mailbox access is not part of the first sign-in.
FORBIDDEN_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
)


def scopes_for(purpose: str = "connect") -> list[str]:
    if purpose == "connect":
        return list(DEFAULT_SCOPES)
    if purpose == "accounts":
        return list(DEFAULT_SCOPES + STORAGE_SCOPES)
    if purpose == "storage":
        return list(DEFAULT_SCOPES + STORAGE_SCOPES)
    if purpose == "restore_email":
        return list(DEFAULT_SCOPES + RESTORE_EMAIL_SCOPES)
    if purpose == "permanent_delete":
        return list(DEFAULT_SCOPES + PERMANENT_DELETE_SCOPES)
    raise ValueError(f"Unknown OAuth purpose: {purpose}")
