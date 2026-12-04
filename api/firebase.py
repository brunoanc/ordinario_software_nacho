from contextlib import closing, contextmanager
from dataclasses import dataclass
import os

import firebase_admin
import httpx
from firebase_admin import App
from google.cloud.firestore import Client as Firestore


@dataclass(frozen=True)
class Firebase:
    app: App
    identity: httpx.Client
    api_key: str
    db: Firestore


@contextmanager
def connect_firebase():
    project_id = os.getenv("FIREBASE_PROJECT_ID")
    auth_emulator = os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
    firestore_emulator = os.getenv("FIRESTORE_EMULATOR_HOST")
    api_key = os.getenv("FIREBASE_API_KEY")

    if not project_id:
        raise RuntimeError("Set FIREBASE_PROJECT_ID before starting Nacho.")

    if project_id.startswith("demo-") and auth_emulator and firestore_emulator and not os.getenv("K_SERVICE"):
        identity_url = f"http://{auth_emulator}/identitytoolkit.googleapis.com/v1/"
        api_key = "demo-key"
    elif auth_emulator or firestore_emulator or project_id.startswith("demo-"):
        raise RuntimeError("Firebase emulators require a local demo project and both emulator hosts.")
    elif not api_key:
        raise RuntimeError("Set FIREBASE_API_KEY before starting Nacho.")
    else:
        identity_url = "https://identitytoolkit.googleapis.com/v1/"

    app = firebase_admin.initialize_app(options={"projectId": project_id, "httpTimeout": 5}, name="nacho")

    try:
        with (
            closing(Firestore(project=project_id)) as db,
            httpx.Client(base_url=identity_url, timeout=5) as identity,
        ):
            yield Firebase(app, identity, api_key, db)
    finally:
        firebase_admin.delete_app(app)
