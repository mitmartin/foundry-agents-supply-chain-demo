"""Upload analytics CSVs to a Microsoft Fabric Lakehouse via OneLake DFS.

What this is
------------
The AnalyticsAdvisor agent talks to a **Microsoft Fabric Data Agent**,
not to the Lakehouse directly. But the Fabric Data Agent has to be
pointed at *some* Lakehouse data, and the customer needs an easy way to
upload our seed CSVs into that Lakehouse so the Data Agent has something
to query.

This script does exactly that — uploads the four analytics CSVs from
`data/seed/analytics/` into the Files area of a Fabric Lakehouse using
the OneLake DFS (Data Lake Storage Gen2) endpoint:

    https://onelake.dfs.fabric.microsoft.com/{workspace}/{lakehouse}.Lakehouse/Files/analytics/

After upload, you go into the Fabric portal and (one-time):
1. Open the Lakehouse → Files → analytics/ — confirm the CSVs are there.
2. Right-click each CSV → "Load to Tables" — turn them into Delta tables.
3. Create a Data Agent → point it at the Lakehouse → publish.
4. Copy the workspace_id (from the URL) and data_agent_id (from the
   published item) into your `.env`:

       FABRIC_WORKSPACE_ID=...
       FABRIC_DATA_AGENT_ID=...

Full walkthrough: see `FABRIC_DATA_AGENT_SETUP.md`.

Auth
----
Uses `DefaultAzureCredential` against the Storage scope
(`https://storage.azure.com/.default`). For local dev that means
`az login` with a user account that has Contributor on the Lakehouse.

Run:
    pip install -r requirements.txt
    azd env set FABRIC_WORKSPACE_NAME    "Contoso Logistics"
    azd env set FABRIC_LAKEHOUSE_NAME    "ContosoAnalytics"
    python data/load_to_fabric_lakehouse.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ANALYTICS_DIR = ROOT / "seed" / "analytics"
TARGET_FOLDER = "analytics"  # subfolder under Files/

ANALYTICS_FILES = [
    "historical_sales.csv",
    "demand_trends.csv",
    "customer_mix.csv",
    "sku_velocity.csv",
]


def _required(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        print(f"ERROR: env var {name} is not set", file=sys.stderr)
        print("       set it with `azd env set` or in your .env file", file=sys.stderr)
        sys.exit(1)
    return val


def main() -> None:
    workspace = _required("FABRIC_WORKSPACE_NAME")
    lakehouse = _required("FABRIC_LAKEHOUSE_NAME")

    try:
        from azure.identity import DefaultAzureCredential
        from azure.storage.filedatalake import DataLakeServiceClient
    except ImportError:
        print(
            "ERROR: azure-storage-file-datalake not installed. "
            "Run `pip install -r requirements.txt`.",
            file=sys.stderr,
        )
        sys.exit(2)

    account_url = "https://onelake.dfs.fabric.microsoft.com"
    print(f"Uploading to {account_url}/{workspace}/{lakehouse}.Lakehouse/Files/{TARGET_FOLDER}/")

    credential = DefaultAzureCredential()
    service = DataLakeServiceClient(account_url=account_url, credential=credential)

    # OneLake addresses the workspace as the "filesystem" and the lakehouse
    # path lives under it. The lakehouse name needs the `.Lakehouse` suffix.
    fs = service.get_file_system_client(file_system=workspace)
    base_path = f"{lakehouse}.Lakehouse/Files/{TARGET_FOLDER}"

    # Ensure the target directory exists. OneLake auto-creates intermediate
    # directories on `create_file()`, but creating it explicitly gives a
    # clearer error message if the lakehouse name is wrong.
    try:
        fs.get_directory_client(base_path).create_directory()
    except Exception as e:  # noqa: BLE001 — surface auth/perm issues clearly
        # `create_directory` raises if it already exists; tolerate that.
        if "PathAlreadyExists" not in str(e):
            print(f"  (note) directory probe: {e}")

    for fname in ANALYTICS_FILES:
        local = ANALYTICS_DIR / fname
        if not local.exists():
            print(f"  ! skipping {fname} — not found at {local}")
            continue
        remote_path = f"{base_path}/{fname}"
        file_client = fs.get_file_client(remote_path)
        size = local.stat().st_size
        print(f"  uploading {fname} ({size:>9,} bytes) → {remote_path}")
        with local.open("rb") as f:
            data = f.read()
        file_client.upload_data(data, overwrite=True)

    print()
    print("Upload complete. Next:")
    print("  1. Open the Fabric portal → your workspace → the lakehouse.")
    print("  2. In Files/analytics/, right-click each CSV → 'Load to Tables'.")
    print("  3. Create a Data Agent over the Lakehouse and publish it.")
    print("  4. Copy the IDs into FABRIC_WORKSPACE_ID and FABRIC_DATA_AGENT_ID.")
    print("  See FABRIC_DATA_AGENT_SETUP.md for the full walkthrough.")


if __name__ == "__main__":
    main()
