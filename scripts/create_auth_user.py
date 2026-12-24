import argparse
import secrets
import sys
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(encoding="utf-8-sig")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.firebase_app import get_firestore_client, initialize_firebase_app
from scripts.set_user_mapping import build_mapping


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a Firebase Auth user and matching users/{uid} document."
    )
    parser.add_argument("--email", required=True, help="Firebase Auth email")
    parser.add_argument(
        "--password",
        default="",
        help="Firebase Auth password. If omitted, a random one is generated and printed once.",
    )
    parser.add_argument("--role", required=True, choices=["student", "faculty"])
    parser.add_argument("--reg-no", default="", help="Student register number")
    parser.add_argument("--faculty-id", default="", help="Faculty ID")
    return parser.parse_args()


def get_or_create_user(email: str, password: str):
    from firebase_admin import auth

    try:
        user = auth.get_user_by_email(email)
        auth.update_user(user.uid, password=password, disabled=False)
        return user, False
    except auth.UserNotFoundError:
        user = auth.create_user(email=email, password=password, disabled=False)
        return user, True
    except Exception as exc:
        message = str(exc)
        if "CONFIGURATION_NOT_FOUND" in message or "No auth provider found" in message:
            raise RuntimeError(
                "Firebase Authentication is not enabled for this project. "
                "Open Firebase Console > Authentication > Get started, then enable "
                "the Email/Password sign-in provider."
            ) from exc
        raise


def main() -> None:
    args = parse_args()
    # Validates --reg-no / --faculty-id before anything is created.
    build_mapping(argparse.Namespace(**vars(args), uid=""))
    initialize_firebase_app()

    password = args.password or secrets.token_urlsafe(12)
    user, created = get_or_create_user(args.email, password)
    mapping = build_mapping(argparse.Namespace(**vars(args), uid=user.uid))
    get_firestore_client().collection("users").document(user.uid).set(mapping)

    print(f"{'Created' if created else 'Updated'} Firebase Auth user: {args.email}")
    print(f"Mapped users/{user.uid} with role={mapping['role']}.")
    if not args.password:
        print(f"Password: {password}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        print(f"Create user failed: {exc}")
        raise SystemExit(1)
