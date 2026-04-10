from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ACTIONS_PATH = Path(__file__).resolve().parent / "airtable_sync_actions.json"
DOWNLOADS_ACTIONS_PATH = Path.home() / "Downloads" / "airtable_sync_actions.json"
BASE_ID = "appw7KqWDQbhfmMz6"
TABLE_IDS = {
    "applicants": "tblJJJY5bl3vpqlsL",
}


def load_dotenv(dotenv_path: Path) -> None:
    if not dotenv_path.exists():
        return
    for line in dotenv_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def chunked(items: list[dict], size: int) -> list[list[dict]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def apply_updates(api_key: str, table_key: str, updates: list[dict]) -> None:
    table_id = TABLE_IDS[table_key]
    url = f"https://api.airtable.com/v0/{BASE_ID}/{table_id}"
    payload = json.dumps({"records": updates, "typecast": True}).encode("utf-8")
    request = Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="PATCH",
    )
    with urlopen(request, timeout=20) as response:
        response.read()


def resolve_actions_path(raw_path: str) -> Path | None:
    candidate = Path(raw_path).expanduser()
    if candidate.exists():
        return candidate.resolve()

    fallback_candidates = []
    if candidate == DEFAULT_ACTIONS_PATH:
        fallback_candidates.extend(
            [
                DOWNLOADS_ACTIONS_PATH,
                ROOT_DIR / "airtable_sync_actions.json",
            ]
        )

    for fallback in fallback_candidates:
        if fallback.exists():
            return fallback.resolve()

    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply exported Airtable sync actions.")
    parser.add_argument(
        "actions_path",
        nargs="?",
        default=str(DEFAULT_ACTIONS_PATH),
        help="Path to airtable_sync_actions.json exported from the HTML report.",
    )
    args = parser.parse_args()

    load_dotenv(ROOT_DIR / ".env")
    api_key = os.environ.get("AIRTABLE_API_KEY", "").strip()
    if not api_key:
        print("ERROR: AIRTABLE_API_KEY is not configured in .env")
        return 1

    actions_path = resolve_actions_path(args.actions_path)
    if actions_path is None:
        print("ERROR: actions file not found.")
        print(f"  - requested: {Path(args.actions_path).expanduser()}")
        print(f"  - checked download fallback: {DOWNLOADS_ACTIONS_PATH}")
        print("  - hint: pass the exported JSON path directly, for example")
        print("    python dashboard\\apply_airtable_sync.py C:\\Users\\<user>\\Downloads\\airtable_sync_actions.json")
        return 1

    payload = json.loads(actions_path.read_text(encoding="utf-8"))
    actions = payload.get("actions", [])
    if not isinstance(actions, list) or not actions:
        print("INFO: no Airtable actions to apply")
        return 0

    grouped_updates: dict[str, dict[str, dict]] = {}
    skipped = 0
    for action in actions:
        if not isinstance(action, dict):
            skipped += 1
            continue
        table_key = str(action.get("table_key", "")).strip()
        record_id = str(action.get("record_id", "")).strip()
        if table_key not in TABLE_IDS or not record_id:
            skipped += 1
            continue

        action_type = str(action.get("type", "")).strip()
        fields: dict[str, object] = {}
        if action_type == "link_program":
            field_name = str(action.get("field_name", "")).strip()
            program_record_id = str(action.get("program_record_id", "")).strip()
            if not field_name or not program_record_id:
                skipped += 1
                continue
            fields[field_name] = [program_record_id]
        elif action_type == "update_fields":
            payload_fields = action.get("fields", {})
            if not isinstance(payload_fields, dict) or not payload_fields:
                skipped += 1
                continue
            fields.update(payload_fields)
        else:
            skipped += 1
            continue

        grouped_updates.setdefault(table_key, {})
        existing = grouped_updates[table_key].setdefault(record_id, {"id": record_id, "fields": {}})
        existing["fields"].update(fields)

    success_count = 0
    failed_count = 0
    for table_key, updates_by_record in grouped_updates.items():
        updates = list(updates_by_record.values())
        print(f"[INFO] applying {len(updates)} updates -> table={table_key}")
        for batch in chunked(updates, 10):
            try:
                apply_updates(api_key, table_key, batch)
                success_count += len(batch)
                print(f"  [OK] batch applied: {len(batch)}")
            except HTTPError as exc:
                failed_count += len(batch)
                body = exc.read().decode("utf-8", errors="replace")
                print(f"  [ERROR] HTTP {exc.code}: {body}")
            except URLError as exc:
                failed_count += len(batch)
                print(f"  [ERROR] connection failed: {exc.reason}")

    print(
        f"[DONE] success={success_count} failed={failed_count} skipped={skipped} source={actions_path}"
    )
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
