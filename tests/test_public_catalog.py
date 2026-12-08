import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from scripts.publish_catalog import InvalidCatalog, stage_catalog, validate_catalog


NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)


def valid_document():
    # A synthetic input for the validator only. The workflow never publishes it.
    return {
        "schemaVersion": 1,
        "version": "1" * 32,
        "publishedAt": "2026-12-08T16:35:42.123456Z",
        "backupCreatedAt": "2026-12-09T11:30:00.000Z",
        "config": {
            "countries": [{"code": "FR", "name": "France", "enabled": True}],
            "servers": [{
                "id": "test-node-01", "name": "Synthetic VPN", "country": "FR",
                "host": "fr200.vpnbook.com", "port": 443, "protocol": "OpenVPN TCP",
                "enabled": True, "tier": "free", "profileAvailable": True,
            }],
            "ads": {
                "enabled": False, "appOpenEnabled": False, "connectEnabled": False,
                "disconnectEnabled": False, "appOpenId": "", "connectId": "",
                "disconnectId": "", "appOpenWait": 15, "cooldown": 0,
            },
            "settings": {
                "maintenance": False, "maintenanceMessage": "", "refreshMinutes": 15,
                "updateUrl": "https://play.google.com/store/apps",
            },
        },
    }


class PublicCatalogTest(unittest.TestCase):
    def test_stages_only_catalog_and_preserves_worker_timestamp(self):
        expected = valid_document()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "http-response"
            site = Path(directory) / "site"
            source.write_text(json.dumps(expected), encoding="utf-8")
            expiry = stage_catalog(source, site, now=NOW)
            self.assertEqual(expiry, NOW + timedelta(hours=23, minutes=30))
            self.assertEqual([path.name for path in site.iterdir()], ["catalog.json"])
            self.assertEqual(json.loads((site / "catalog.json").read_text()), expected)

    def test_primary_capture_only_adds_its_own_issuance_time(self):
        expected = valid_document()
        expected.pop("backupCreatedAt")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "primary-response"
            site = Path(directory) / "site"
            source.write_text(json.dumps(expected), encoding="utf-8")
            expiry = stage_catalog(source, site, now=NOW, from_primary=True)
            self.assertEqual(expiry, NOW + timedelta(hours=24))
            published = json.loads((site / "catalog.json").read_text())
            self.assertEqual(published.pop("backupCreatedAt"), "2026-12-09T12:00:00Z")
            self.assertEqual(published, expected)
            stale = valid_document()
            source.write_text(json.dumps(stale), encoding="utf-8")
            with self.assertRaises(InvalidCatalog):
                stage_catalog(source, site, now=NOW, from_primary=True)

    def test_bad_replies_cannot_stage_or_replace_an_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "http-response"
            site = Path(directory) / "site"
            for raw in ["Hello World!", '{"error":"Backup release is unavailable."}']:
                source.write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError):
                    stage_catalog(source, site, now=NOW)
                self.assertFalse(site.exists())
            source.write_text(json.dumps(valid_document()), encoding="utf-8")
            stage_catalog(source, site, now=NOW)
            staged = (site / "catalog.json").read_bytes()
            source.write_text('{"version":"one","version":"two"}', encoding="utf-8")
            with self.assertRaises(InvalidCatalog):
                stage_catalog(source, site, now=NOW)
            self.assertEqual((site / "catalog.json").read_bytes(), staged)

    def test_stale_future_and_out_of_order_timestamps_are_rejected(self):
        for value in (
            "2026-12-08T12:00:00Z", "2026-12-09T13:00:00Z",
            "2026-12-08T16:35:42.123455Z", "2026-12-09T11:30:00+02:00",
        ):
            data = valid_document()
            data["backupCreatedAt"] = value
            with self.subTest(timestamp=value), self.assertRaises(InvalidCatalog):
                validate_catalog(data, NOW)

    def test_rejects_private_keys_and_fixture_data_at_any_boundary(self):
        original = valid_document()
        cases = [{
            **original, "profiles": [],
        }, {
            **original, "version": "fixture-v1",
        }]
        for field, value in (
            ("password", "synthetic"),
            ("profile", "client"),
            ("host", "localhost"),
            ("host", "vpn.example.com"),
            ("host", "192.168.1.10"),
        ):
            case = copy.deepcopy(original)
            case["config"]["servers"][0][field] = value
            cases.append(case)
        for data in cases:
            with self.assertRaises(InvalidCatalog):
                validate_catalog(data, NOW)

    def test_maintenance_publication_can_intentionally_have_no_servers(self):
        data = valid_document()
        data["config"]["servers"] = []
        with self.assertRaises(InvalidCatalog):
            validate_catalog(data, NOW)
        data["config"]["settings"]["maintenance"] = True
        self.assertIsNotNone(validate_catalog(data, NOW))
