import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.firebase_app import get_firestore_client, validate_service_account_file


FACULTY_DATA_PATH = Path(os.getenv("FACULTY_DATA_PATH", ROOT / "faculty_data.json"))


def load_faculty() -> list[dict]:
    if not FACULTY_DATA_PATH.exists():
        raise RuntimeError(
            f"Faculty data file not found: {FACULTY_DATA_PATH}. "
            "Copy faculty_data.example.json to faculty_data.json and fill in real records, "
            "or set FACULTY_DATA_PATH to point at your data file."
        )
    with open(FACULTY_DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    try:
        from google.api_core.exceptions import GoogleAPIError, PermissionDenied
    except ImportError:
        GoogleAPIError = Exception
        PermissionDenied = Exception

    validate_service_account_file()
    db = get_firestore_client()
    faculty_records = load_faculty()

    try:
        for faculty in faculty_records:
            db.collection("faculty").document(faculty["faculty_id"]).set(faculty)
    except PermissionDenied as exc:
        raise RuntimeError(
            "Firestore permission denied. Check the service account and Firestore API."
        ) from exc
    except GoogleAPIError as exc:
        raise RuntimeError(f"Faculty import failed: {exc}") from exc

    print(f"Imported {len(faculty_records)} faculty records into Firestore.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        print(f"Import failed: {exc}")
        raise SystemExit(1)
