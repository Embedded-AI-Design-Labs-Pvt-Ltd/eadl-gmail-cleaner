import sys

from eadl_gmail_cleaner.app import clean_mailbox, main

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "clean":
        raise SystemExit(clean_mailbox())
    main()
