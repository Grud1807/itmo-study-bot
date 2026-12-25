"""Safely set one .env value without echoing it to the terminal."""

import getpass
import sys
from pathlib import Path


ALLOWED = {
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_OWNER_ID",
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "LMS_ICAL_URL",
    "FUTOKE_ICAL_URL",
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in ALLOWED:
        raise SystemExit("Usage: set_env_value.py <{}>".format("|".join(sorted(ALLOWED))))
    key = sys.argv[1]
    value = getpass.getpass("Paste {} (input is hidden), then press Enter: ".format(key)).strip()
    if not value:
        raise SystemExit("Empty value; nothing changed")
    path = Path(".env")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    output = []
    replaced = False
    for line in lines:
        if line.startswith(key + "="):
            output.append(key + "=" + value)
            replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(key + "=" + value)
    path.write_text("\n".join(output) + "\n", encoding="utf-8")
    print("{} saved to .env".format(key))


if __name__ == "__main__":
    main()
