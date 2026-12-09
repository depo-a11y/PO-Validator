"""Regenerate vendors_snapshot.json, the Shopify vendor list the check falls back to.

The snapshot holds Shopify vendor names only (public on the storefront). Drive folder names
are business data: this prints how they map, and never writes them to disk.

Reads credentials from the environment, or a gitignored .streamlit/secrets.toml:
  SHOPIFY_STORE + SHOPIFY_ADMIN_TOKEN, or SHOPIFY_STORE + SHOPIFY_CLIENT_ID + SHOPIFY_CLIENT_SECRET
  DRIVE_SEASON_FOLDER_ID + (GOOGLE_SA_KEYFILE, a service-account JSON path, or gcp_service_account)
  VENDOR_FOLDER_MAP, or the gitignored vendor_folder_map.local.json, for folder aliases

  python3 tools/refresh_vendor_snapshot.py [--dry-run]
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import vendor_check as vc


def _secrets_toml():
    path = ROOT / ".streamlit" / "secrets.toml"
    if not path.exists():
        return {}
    import tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    env = dict(os.environ)
    if env.get("GOOGLE_SA_KEYFILE"):
        with open(env["GOOGLE_SA_KEYFILE"]) as f:
            env["gcp_service_account"] = f.read()
    cfg = vc.config_from(_secrets_toml(), env)
    shopify, drive, prov = vc.load_sources(cfg)
    for src, how in prov.items():
        print(f"{src:8} {how}")
    known = vc.build_known(shopify, drive, folder_map=vc.folder_map_from(cfg))
    print("\nDrive folder -> vendor (terminal only, never written)")
    for r in known.drive_rows:
        extra = f"  (store: {', '.join(r['store'])})" if r.get("store") else ""
        print(f"  {r['folder']!r:45} {r['result']:40} {', '.join(r['vendors'])}{extra}")
    if prov["shopify"] != "live":
        print("\nShopify was not fetched live: snapshot not written")
        return
    if args.dry_run:
        print("\n--dry-run: snapshot not written")
        return
    with open(vc.SNAPSHOT_PATH, "w") as f:
        json.dump({"generated_at": datetime.date.today().isoformat(),
                   "shopify_vendors": sorted(shopify)}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"\nwrote {vc.SNAPSHOT_PATH.name}: {len(shopify)} Shopify vendors")


if __name__ == "__main__":
    main()
