"""Validate an exported public catalog and stage only catalog.json for Pages."""

import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


MAX_BYTES = 1024 * 1024
MAX_AGE = timedelta(hours=24)
UTC_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z")
PRODUCTION_VERSION = re.compile(r"[a-f0-9]{32}")
SERVER_ID = re.compile(r"[a-zA-Z0-9-]{8,40}")
COUNTRY_CODE = re.compile(r"[A-Z]{2}")
AD_ID = re.compile(r"ca-app-pub-[0-9]{16}/[0-9]{10}")
HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
NONPUBLIC_SUFFIXES = {
    "example", "invalid", "internal", "local", "localhost", "test",
    "example.com", "example.net", "example.org",
}
AD_SWITCHES = {"enabled", "appOpenEnabled", "connectEnabled", "disconnectEnabled"}
AD_IDS = {"appOpenId", "connectId", "disconnectId"}
OPTIONAL_SETTINGS = {"appName": 80, "supportEmail": 190, "minimumVersion": 30, "updateUrl": 500}


class InvalidCatalog(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidCatalog(message)


def object_fields(value, required, optional=()):
    require(
        isinstance(value, dict) and required <= value.keys() <= required.union(optional),
        "An object has missing or unapproved fields.",
    )


def unique_object(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "A JSON object has duplicate fields.")
    return value


def text(value, limit):
    return (
        isinstance(value, str)
        and len(value) <= limit
        and not re.search(r"[\x00-\x1f\x7f]", value)
        and not re.search(r"-----BEGIN |(?:privatekey|tls-auth|tls-crypt)\s*=", value, re.I)
    )


def whole_number(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def checked_time(value):
    require(isinstance(value, str) and UTC_TIMESTAMP.fullmatch(value), "Invalid UTC timestamp.")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def public_host(host):
    if not text(host, 253):
        return False
    try:
        address = ipaddress.ip_address(host)
        return address.is_global and not address.is_multicast and "%" not in host
    except ValueError:
        host = host.rstrip(".").lower()
        labels = host.split(".")
        return (
            len(labels) > 1
            and any(character.isalpha() for character in labels[-1])
            and all(HOST_LABEL.fullmatch(label) for label in labels)
            and not any(
                host == suffix or host.endswith("." + suffix) for suffix in NONPUBLIC_SUFFIXES
            )
        )


def validate_catalog(document, now):
    object_fields(document, {"schemaVersion", "version", "publishedAt", "backupCreatedAt", "config"})
    require(whole_number(document["schemaVersion"], 1, 1), "Unsupported catalog schema.")
    version = document["version"]
    require(
        isinstance(version, str) and PRODUCTION_VERSION.fullmatch(version),
        "Missing the production release version.",
    )
    published = checked_time(document["publishedAt"])
    issued = checked_time(document["backupCreatedAt"])
    expiry = issued + MAX_AGE
    require(published <= issued <= now < expiry, "The snapshot is expired or has invalid dates.")

    config = document["config"]
    object_fields(config, {"countries", "servers", "ads", "settings"})
    countries = config["countries"]
    servers = config["servers"]
    require(isinstance(countries, list) and len(countries) <= 250, "Invalid country list.")
    require(isinstance(servers, list) and len(servers) <= 1000, "Invalid server list.")
    country_codes = set()
    for country in countries:
        object_fields(country, {"code", "name", "enabled"})
        code = country["code"]
        require(
            text(code, 2)
            and COUNTRY_CODE.fullmatch(code)
            and code not in country_codes
            and text(country["name"], 80)
            and country["name"].strip()
            and country["enabled"] is True,
            "Invalid country metadata.",
        )
        country_codes.add(code)

    server_ids = set()
    for server in servers:
        object_fields(
            server,
            {"id", "name", "country", "host", "port", "protocol", "enabled", "tier", "profileAvailable"},
            {"city", "capacity"},
        )
        server_id = server["id"]
        require(
            text(server_id, 40)
            and SERVER_ID.fullmatch(server_id)
            and server_id not in server_ids
            and text(server["name"], 100)
            and server["name"].strip()
            and text(server["country"], 2)
            and server["country"] in country_codes
            and public_host(server["host"])
            and whole_number(server["port"], 1, 65535)
            and server["protocol"] in ("OpenVPN TCP", "OpenVPN UDP", "WireGuard")
            and server["enabled"] is True
            and server["tier"] in ("free", "premium")
            and type(server["profileAvailable"]) is bool
            and (
                not server["profileAvailable"]
                or (server["tier"] == "free" and server["protocol"] in ("OpenVPN TCP", "OpenVPN UDP"))
            )
            and ("city" not in server or text(server["city"], 80))
            and ("capacity" not in server or whole_number(server["capacity"], 1, 100000)),
            "Invalid public server metadata.",
        )
        server_ids.add(server_id)

    ads = config["ads"]
    object_fields(ads, AD_SWITCHES | AD_IDS | {"appOpenWait", "cooldown"})
    require(
        all(type(ads[key]) is bool for key in AD_SWITCHES)
        and all(
            ads[key] == "" or (text(ads[key], 80) and AD_ID.fullmatch(ads[key]))
            for key in AD_IDS
        )
        and whole_number(ads["appOpenWait"], 0, 30)
        and whole_number(ads["cooldown"], 0, 3600),
        "Invalid public ad settings.",
    )

    settings = config["settings"]
    object_fields(
        settings, {"maintenance", "maintenanceMessage", "refreshMinutes"}, OPTIONAL_SETTINGS
    )
    require(
        type(settings["maintenance"]) is bool
        and (settings["maintenance"] or bool(server_ids))
        and text(settings["maintenanceMessage"], 300)
        and whole_number(settings["refreshMinutes"], 1, 1440)
        and all(text(settings[key], limit) for key, limit in OPTIONAL_SETTINGS.items() if key in settings),
        "Invalid public app settings.",
    )
    if settings.get("updateUrl"):
        url = urlsplit(settings["updateUrl"])
        require(
            url.scheme == "https" and public_host(url.hostname) and url.username is None
            and url.password is None,
            "Invalid public update URL.",
        )
    return expiry


def stage_catalog(source, site, *, now, from_primary=False):
    with source.open("rb") as incoming:
        payload = incoming.read(MAX_BYTES + 1)
    require(len(payload) <= MAX_BYTES, "Public catalog exceeds the size limit.")
    document = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    if from_primary:
        require(
            isinstance(document, dict) and "backupCreatedAt" not in document,
            "Expected a primary catalog without a backup timestamp.",
        )
        document["backupCreatedAt"] = now.isoformat().replace("+00:00", "Z")
    expiry = validate_catalog(document, now)
    # The staged catalog keeps its Worker issuance or direct capture time.
    site.mkdir(parents=True, exist_ok=True)
    snapshot = site / "catalog.json"
    snapshot.write_text(json.dumps(document, ensure_ascii=True, separators=(",", ":")) + "\n", encoding="utf-8")
    return expiry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("worker", "primary"), default="worker")
    parser.add_argument("input", type=Path)
    parser.add_argument("site", type=Path)
    args = parser.parse_args()
    try:
        expiry = stage_catalog(
            args.input,
            args.site,
            now=datetime.now(timezone.utc),
            from_primary=args.source == "primary",
        )
    except InvalidCatalog as error:
        print(f"Catalog rejected: {error}", file=sys.stderr)
        return 1
    except (ValueError, OSError, OverflowError, RecursionError):
        # A parse or disk error can contain untrusted input. Do not log it.
        print("Catalog rejected: data could not be validated.", file=sys.stderr)
        return 1
    print(int(expiry.timestamp()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
