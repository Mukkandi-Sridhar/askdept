"""Create a login and a student record for every row in the students CSV.

New accounts get a random password, written to student_logins.csv (gitignored). Hand each
student their own line, then delete the file. Existing accounts keep their password.
"""

import csv
import os
import secrets
import sys

sys.path.append(os.path.abspath("."))

import firebase_admin
from firebase_admin import auth, credentials, firestore

from backend.core.config import settings


CSV_PATH = os.getenv("CSV_PATH", "students_data_new.csv")
EMAIL_DOMAIN = os.getenv("STUDENT_EMAIL_DOMAIN", "example.edu")
LOGINS_PATH = "student_logins.csv"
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


def save_login(reg_no: str, email: str, password: str) -> None:
    fd = os.open(LOGINS_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8", newline="") as file:
        csv.writer(file).writerow([reg_no, email, password])


def setup_student(row: dict[str, str]) -> tuple[str, str]:
    reg_no = _clean(row.get("reg_no")).upper()
    if not reg_no:
        raise ValueError("missing reg_no")

    name = _clean(row.get("name"))
    email = f"{reg_no.lower()}@{EMAIL_DOMAIN}"
    password = secrets.token_urlsafe(9)

    try:
        user = auth.create_user(email=email, password=password)
        created = True
        save_login(reg_no, email, password)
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

    with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as file:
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
    if created:
        print(f"Passwords for new accounts are in {LOGINS_PATH}. Hand them out, then delete it.")


if __name__ == "__main__":
    main()
