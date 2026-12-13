"""EADL AI Gmail Cleaner desktop application."""

__version__ = "2.1.0"
__product__ = "EADL AI Gmail Cleaner"
__brand__ = "Embedded AI Labs"
__company__ = "Embedded AI Design Labs Pvt Ltd"
__website__ = "https://www.embedailabs.com"
__copyright__ = "© 2026"
__confidential__ = "Confidential"
__author__ = "Muhammad Samiullah"
__email__ = "info@embedailabs.com"


def copyright_lines() -> tuple[str, ...]:
    """One readable line each, in display order."""
    return (
        __copyright__,
        __confidential__,
        __company__,
        f"Author - {__author__}",
        __email__,
        __website__,
    )
