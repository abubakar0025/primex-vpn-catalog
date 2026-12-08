# PrimeX VPN catalog backup

This repository is the public mirror for PrimeX VPN's published server catalog. It stores public configuration metadata only. Connection profiles and credentials are stored separately on the backup service.

Until the first verified production snapshot is available, the catalog endpoint is intentionally absent.

The [publication workflow](.github/workflows/publish-catalog.yml) runs at minutes 17 and 47 of each hour, or on manual dispatch. It prefers the Worker’s public catalog over HTTPS. If the Worker is unreachable or returns a transient server error, it fetches the primary public catalog directly. A successful Worker HTTP response with invalid data stops publication. The independent validator rejects unexpected fields, preview version IDs, private endpoint addresses, malformed responses, and snapshots at least 24 hours old. It preserves the Worker’s issuance timestamp or records the time of a successful direct capture. The Pages artifact contains only `catalog.json` at the site root.

If no valid catalog can be captured, the workflow skips deployment. Any previous deployment can still be served as static bytes. Clients enforce the snapshot expiry from `backupCreatedAt`.

Run validator tests locally with `python3 -m unittest discover -s tests`.
