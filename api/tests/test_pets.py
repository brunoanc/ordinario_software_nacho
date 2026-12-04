from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from api.pets import Pet, evolve_pet


def register_and_login(client):
    credentials = {"email": f"test-{uuid4().hex}@example.com", "password": "NachoLocal-42"}
    registration = client.post("/auth/register", json=credentials)
    assert registration.status_code == 201

    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    return registration.json()["uid"], {"Authorization": "Bearer " + login.json()["access_token"]}


def test_one_pet_per_account_and_no_cross_account_access(client):
    first_uid, first_headers = register_and_login(client)
    second_uid, second_headers = register_and_login(client)
    assert client.get("/pet").status_code == 401
    assert client.post("/pet").status_code == 401
    assert client.get("/pet", headers=first_headers).status_code == 404

    # Concurrent creates must produce one document for the authenticated UID.
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(client.post, "/pet", headers=first_headers) for _ in range(2)]
        responses = sorted((request.result() for request in requests), key=lambda response: response.status_code)

    assert [response.status_code for response in responses] == [201, 409]
    first_pet = responses[0].json()
    assert first_pet["name"] == "Nacho"
    assert (first_pet["hunger"], first_pet["energy"], first_pet["hygiene"]) == (20, 80, 80)
    assert (first_pet["health"], first_pet["happiness"], first_pet["is_sleeping"]) == (100, 60, False)

    other_uid = {"uid": first_uid}
    assert client.get("/pet", headers=second_headers, params=other_uid).status_code == 404
    second_creation = client.post("/pet", headers=second_headers, params=other_uid, json=other_uid)
    assert second_creation.status_code == 201
    second_pet = second_creation.json()
    assert second_pet["name"] == "Nacho"
    assert second_pet["last_simulated_at"] != first_pet["last_simulated_at"]

    first_read = client.get("/pet", headers=first_headers, params={"uid": second_uid})
    second_read = client.get("/pet", headers=second_headers, params=other_uid)
    assert first_read.status_code == second_read.status_code == 200
    assert first_read.json() == first_pet
    assert second_read.json() == second_pet
    assert client.post("/pet", headers=second_headers).status_code == 409


def test_create_pet_validates_and_saves_a_custom_name(client):
    uid, headers = register_and_login(client)

    for name in ("", "  ", "x" * 31, None, 123):
        invalid = client.post("/pet", headers=headers, json={"name": name})
        assert invalid.status_code == 422
        assert invalid.json()["detail"][0]["loc"] == ["body", "name"]

    malformed = client.post("/pet", headers={**headers, "Content-Type": "application/json"}, content=b"\xff")
    assert malformed.status_code == 400
    assert client.get("/pet", headers=headers).status_code == 404

    created = client.post("/pet", headers=headers, json={"name": " Luna "})
    assert created.status_code == 201
    assert created.json()["name"] == "Luna"
    assert client.get("/pet", headers=headers).json() == created.json()
    assert client.app.state.firebase.db.document("pets", uid).get().to_dict()["name"] == "Luna"
    assert client.post("/pet", headers=headers, json={"name": "Otro"}).status_code == 409

    _, default_headers = register_and_login(client)
    default = client.post("/pet", headers=default_headers, json={})
    assert default.status_code == 201
    assert default.json()["name"] == "Nacho"


def test_care_persists_for_authenticated_account_only(client):
    first_uid, first_headers = register_and_login(client)
    second_uid, second_headers = register_and_login(client)
    care = {"action": "feed"}
    assert client.post("/pet/care", json=care).status_code == 401
    assert client.post("/pet/care", headers=first_headers, json=care).status_code == 404

    first = client.post("/pet", headers=first_headers)
    second = client.post("/pet", headers=second_headers)
    assert first.status_code == second.status_code == 201
    second_pet = second.json()

    document = client.app.state.firebase.db.document("pets", first_uid)
    document.update({"hunger": 40, "hygiene": 55})
    expected = {**first.json(), "hunger": 40, "hygiene": 55}

    assert client.post("/pet/care", headers=first_headers, json={"action": "fly"}).status_code == 422
    assert client.post("/pet/care", headers=first_headers, json={**care, "uid": second_uid}).status_code == 422
    assert client.get("/pet", headers=first_headers).json() == expected

    for action, changes in [
        ("feed", {"hunger": 15}),
        ("feed", {"hunger": 0}),
        ("sleep", {"is_sleeping": True}),
        ("sleep", {"is_sleeping": True}),
        ("wake", {"is_sleeping": False}),
        ("wake", {"is_sleeping": False}),
        ("clean", {"hygiene": 85}),
        ("clean", {"hygiene": 100}),
    ]:
        result = client.post(
            "/pet/care", headers=first_headers, params={"uid": second_uid}, json={"action": action}
        )
        expected.update(changes)
        assert result.status_code == 200
        assert result.json() == expected
        assert client.get("/pet", headers=first_headers).json() == expected
        assert client.get("/pet", headers=second_headers).json() == second_pet


def test_time_is_persisted_once_across_get_and_care(client):
    uid, headers = register_and_login(client)
    start = datetime(2026, 12, 4, 12, tzinfo=UTC)
    document = client.app.state.firebase.db.document("pets", uid)

    with patch("api.pets.datetime", wraps=datetime) as clock:
        clock.now.return_value = start
        assert client.post("/pet", headers=headers).status_code == 201
        document.update({"hunger": 78, "energy": 60, "hygiene": 61})

        clock.now.return_value = start + timedelta(minutes=37)
        with ThreadPoolExecutor(max_workers=2) as executor:
            read = executor.submit(client.get, "/pet", headers=headers)
            feed = executor.submit(client.post, "/pet/care", headers=headers, json={"action": "feed"})
            assert read.result().status_code == feed.result().status_code == 200

        fed = feed.result().json()
        assert (fed["hunger"], fed["energy"], fed["hygiene"], fed["health"]) == (57, 56, 59, 96)
        assert datetime.fromisoformat(fed["last_simulated_at"]) == start + timedelta(minutes=30)
        assert client.get("/pet", headers=headers).json() == fed
        stored = document.get().to_dict()
        assert (stored["hunger"], stored["health"], stored["last_simulated_at"]) == (
            57, 96, start + timedelta(minutes=30)
        )

        clock.now.return_value = start + timedelta(minutes=45)
        sleeping = client.post("/pet/care", headers=headers, json={"action": "sleep"})
        assert sleeping.status_code == 200
        assert sleeping.json()["is_sleeping"] is True
        assert (sleeping.json()["energy"], sleeping.json()["health"]) == (54, 97)

        clock.now.return_value = start + timedelta(minutes=60)
        awake = client.post("/pet/care", headers=headers, json={"action": "wake"})
        assert awake.status_code == 200
        assert awake.json()["is_sleeping"] is False
        assert (awake.json()["energy"], awake.json()["health"]) == (57, 98)

        clock.now.return_value = start + timedelta(minutes=75)
        updated = client.get("/pet", headers=headers)
        assert updated.status_code == 200
        assert (updated.json()["energy"], updated.json()["health"]) == (55, 99)
        assert client.get("/pet", headers=headers).json() == updated.json()
        stored = document.get().to_dict()
        assert (stored["energy"], stored["health"], stored["last_simulated_at"]) == (
            55, 99, start + timedelta(minutes=75)
        )


def test_wellbeing_thresholds_and_long_inactivity():
    start = datetime(2026, 12, 4, 12, tzinfo=UTC)
    pet = Pet(
        name="Nacho", hunger=20, energy=80, hygiene=80, health=50,
        happiness=60, is_sleeping=False, last_simulated_at=start,
    )

    after_one_interval = start + timedelta(minutes=15)
    for low_need in ({"energy": 22}, {"hygiene": 21}):
        critical_pet = pet.model_copy(update=low_need)
        assert evolve_pet(critical_pet, after_one_interval).health == 48

    after_a_year = start + timedelta(days=365)
    updated = evolve_pet(pet, after_a_year + timedelta(minutes=7))
    assert (updated.hunger, updated.energy, updated.hygiene, updated.health) == (100, 0, 0, 0)
    assert updated.last_simulated_at == after_a_year


def test_rename_play_and_history_stay_with_the_owner(client):
    uid, headers = register_and_login(client)
    other_uid, other_headers = register_and_login(client)
    assert client.patch("/pet", headers=headers, json={"name": "Nachito"}).status_code == 404
    assert client.get("/pet/history", headers=headers).status_code == 404

    assert client.post("/pet", headers=headers).status_code == 201
    other = client.post("/pet", headers=other_headers)
    assert other.status_code == 201
    assert client.patch("/pet", headers=headers, json={"name": "  "}).status_code == 422
    renamed = client.patch("/pet", headers=headers, params={"uid": other_uid}, json={"name": " Nachito "})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Nachito"
    assert client.get("/pet", headers=headers).json() == renamed.json()
    assert client.get("/pet/history", headers=headers).json() == []

    for action in ("sleep", "sleep"):
        assert client.post("/pet/care", headers=headers, json={"action": action}).status_code == 200
    assert client.post("/pet/care", headers=headers, json={"action": "play"}).status_code == 409
    assert client.post("/pet/care", headers=headers, json={"action": "wake"}).status_code == 200

    first_play = client.post("/pet/care", headers=headers, json={"action": "play"})
    assert first_play.status_code == 200
    assert (first_play.json()["energy"], first_play.json()["happiness"]) == (65, 80)
    second_play = client.post("/pet/care", headers=headers, json={"action": "play"})
    assert second_play.status_code == 200
    assert (second_play.json()["energy"], second_play.json()["happiness"]) == (50, 100)
    assert client.get("/pet", headers=headers).json() == second_play.json()

    document = client.app.state.firebase.db.document("pets", uid)
    document.update({"energy": 14})
    assert client.post("/pet/care", headers=headers, json={"action": "play"}).status_code == 409
    assert client.get("/pet", headers=other_headers).json() == other.json()
    assert client.get("/pet/history", headers=other_headers, params={"uid": uid}).json() == []

    history = client.get("/pet/history", headers=headers)
    assert history.status_code == 200
    events = history.json()
    assert [event["action"] for event in events] == ["play", "play", "wake", "sleep"]
    assert events[0]["pet"] == second_play.json()
    assert [datetime.fromisoformat(event["applied_at"]) for event in events] == sorted(
        (datetime.fromisoformat(event["applied_at"]) for event in events), reverse=True
    )

    for action in ("sleep", "wake") * 10:
        assert client.post("/pet/care", headers=headers, json={"action": action}).status_code == 200

    recent = client.get("/pet/history", headers=headers)
    assert recent.status_code == 200
    assert [event["action"] for event in recent.json()] == ["wake", "sleep"] * 10
