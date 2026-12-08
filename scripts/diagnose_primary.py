"""Check a primary catalog in memory, with no publication output."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from scripts.publish_catalog import (
    InvalidCatalog,
    MAX_BYTES,
    unique_object,
    validate_catalog,
)


def count_ready_free_servers(primary, now):
    if not isinstance(primary, dict) or "backupCreatedAt" in primary:
        raise InvalidCatalog("Primary response must be a release without a backup timestamp.")
    # The primary response does not carry a backup issuance time. This in-memory
    # value lets the diagnostic reuse the mirror validator without staging a file.
    hypothetical_snapshot = {
        **primary,
        "backupCreatedAt": now.isoformat().replace("+00:00", "Z"),
    }
    validate_catalog(hypothetical_snapshot, now)

    config = primary["config"]
    if config["settings"]["maintenance"]:
        return 0
    return sum(
        server["enabled"]
        and server["tier"] == "free"
        and server["profileAvailable"]
        and server["protocol"] in ("OpenVPN TCP", "OpenVPN UDP")
        for server in config["servers"]
    )


def main():
    try:
        with Path(sys.argv[1]).open("rb") as incoming:
            payload = incoming.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise InvalidCatalog("Primary response exceeded the size limit.")
        primary = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
        count = count_ready_free_servers(primary, datetime.now(timezone.utc))
    except InvalidCatalog as error:
        # InvalidCatalog messages are fixed validator labels with no input.
        print(f"Primary release validation failed: {error}")
    except (ValueError, OSError, OverflowError, RecursionError):
        print("Primary release validation failed: invalid response encoding or structure.")
    else:
        print(f"Primary release validation passed. Ready free OpenVPN servers: {count}.")


if __name__ == "__main__":
    main()
