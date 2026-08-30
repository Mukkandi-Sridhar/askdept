import csv
import os
import sys

sys.path.append(os.path.abspath("."))

import firebase_admin
from firebase_admin import auth, credentials, firestore

from backend.core.config import settings


CSV_PATH = "students_data_new.csv"
STUDENT_FIELDS = [
    "reg_no",
    "name",
    "program",
    "gender",
    "category",
    "performance",
    "cgpa",
    "backlogs",
    "risk",
    "strengths",
    "weaknesses",
    "activities",
    "certifications",
    "placement",
]


try:
    firebase_admin.get_app()
except ValueError:
    cred = credentials.Certificate(settings.firebase_service_account_path)
    firebase_admin.initialize_app(cred)


db = firestore.client()


def _clean(value: str | None) -> str:
    return (value or "").strip()


def setup_student(row: dict[str, str]) -> str:
    reg_no = _clean(row.get("reg_no")).upper()
    if not reg_no:
        raise ValueError("missing reg_no")

    name = _clean(row.get("name"))
    email = f"{reg_no.lower()}@example.edu"
    password = reg_no.lower()

    try:
        user = auth.create_user(email=email, password=password)
        created = True
    except auth.EmailAlreadyExistsError:
        user = auth.get_user_by_email(email)
        created = False

    uid = user.uid
    mapping = {
        "uid": uid,
        "email": email,
        "reg_no": reg_no,
        "role": "student",
    }
    db.collection("users").document(uid).set(mapping)

    student_data = {field: _clean(row.get(field)) for field in STUDENT_FIELDS}
    student_data["reg_no"] = reg_no
    db.collection("students").document(reg_no).set(student_data)

    if created:
        return "created", f"✓ {reg_no} | {name} | uid={uid}"
    return "updated", f"~ {reg_no} already existed, updated mapping"


def main() -> None:
    created = 0
    updated = 0
    errors = 0

    with open(CSV_PATH, "r", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        for row in reader:
            reg_no = _clean(row.get("reg_no")).upper() or "UNKNOWN"
            try:
                status, message = setup_student(row)
                print(message)
                if status == "created":
                    created += 1
                else:
                    updated += 1
            except Exception as exc:
                print(f"✗ {reg_no} ERROR: {exc}")
                errors += 1

    print(f"Done: {created} created, {updated} updated, {errors} errors")


if __name__ == "__main__":
    main()
