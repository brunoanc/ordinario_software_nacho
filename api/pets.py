from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from google.api_core.exceptions import Aborted, AlreadyExists, GoogleAPIError
from google.cloud.firestore import SERVER_TIMESTAMP, DocumentReference, Query, Transaction, transactional
from google.cloud.firestore import Client as Firestore
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from api.auth import Account, current_account
from api.errors import (
    error_response,
    invalid_session_response,
    malformed_body_response,
    validation_error_response,
)


router = APIRouter(
    prefix="/pet",
    tags=["pet"],
    responses={
        401: invalid_session_response,
        503: error_response("Authentication or storage is temporarily unavailable. Try again later."),
    },
)

PetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Level = Annotated[int, Field(ge=0, le=100)]
CareAction = Literal["feed", "sleep", "wake", "clean", "play"]
DEFAULT_PET_NAME = "Nacho"
SIMULATION_INTERVAL = timedelta(minutes=15)
pet_not_found_response = error_response("The authenticated account does not have a pet.")


class Pet(BaseModel):
    name: str
    hunger: Level
    energy: Level
    hygiene: Level
    health: Level
    happiness: Level
    is_sleeping: bool
    last_simulated_at: AwareDatetime


class CareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: CareAction


class CreatePet(BaseModel):
    name: PetName = Field(
        default=DEFAULT_PET_NAME,
        description="Pet name after trimming leading and trailing spaces.",
    )


class RenamePet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: PetName


class CareEvent(BaseModel):
    action: CareAction
    applied_at: AwareDatetime
    pet: Pet


def evolve_pet(pet: Pet, now: datetime) -> Pet:
    intervals = (now - pet.last_simulated_at) // SIMULATION_INTERVAL

    if intervals <= 0:
        return pet

    hunger, energy, hygiene, health = pet.hunger, pet.energy, pet.hygiene, pet.health

    # shortcut: use one sleep state per interval, track sleep time if intervals need finer precision
    for _ in range(intervals):
        previous = hunger, energy, hygiene, health
        hunger = min(100, hunger + 2)
        energy = min(100, energy + 3) if pet.is_sleeping else max(0, energy - 2)
        hygiene = max(0, hygiene - 1)
        is_critical = hunger >= 80 or energy <= 20 or hygiene <= 20
        health = max(0, health - 2) if is_critical else min(100, health + 1)

        if (hunger, energy, hygiene, health) == previous:
            break

    return pet.model_copy(
        update={
            "hunger": hunger,
            "energy": energy,
            "hygiene": hygiene,
            "health": health,
            "last_simulated_at": pet.last_simulated_at + intervals * SIMULATION_INTERVAL,
        }
    )


def update_pet_in_transaction(
    transaction: Transaction,
    document: DocumentReference,
    now: datetime,
    action: CareAction | None,
    name: str | None,
) -> Pet:
    snapshot = document.get(transaction=transaction, retry=None, timeout=5)

    if not snapshot.exists:
        raise HTTPException(404, "This account does not have a pet.")

    stored_pet = Pet.model_validate(snapshot.to_dict())
    before_care = evolve_pet(stored_pet, now) if name is None else stored_pet
    pet = before_care

    match action:
        case "feed":
            pet = pet.model_copy(update={"hunger": max(0, pet.hunger - 25)})
        case "sleep" | "wake":
            pet = pet.model_copy(update={"is_sleeping": action == "sleep"})
        case "clean":
            pet = pet.model_copy(update={"hygiene": min(100, pet.hygiene + 30)})
        case "play":
            if pet.is_sleeping or pet.energy < 15:
                raise HTTPException(409, "The pet must be awake and have at least 15 energy to play.")

            pet = pet.model_copy(update={"energy": pet.energy - 15, "happiness": min(100, pet.happiness + 20)})

    if name is not None:
        pet = pet.model_copy(update={"name": name})

    if pet != stored_pet:
        transaction.update(document, pet.model_dump())

    if action is not None and pet != before_care:
        event = {"action": action, "applied_at": SERVER_TIMESTAMP, "pet": pet.model_dump()}
        transaction.create(document.collection("history").document(), event)

    return pet


def update_pet(db: Firestore, uid: str, *, action: CareAction | None = None, name: str | None = None) -> Pet:
    document = db.document("pets", uid)
    now = datetime.now(UTC)

    try:
        # The SDK wrapper tracks retries, so create one per request.
        return transactional(update_pet_in_transaction)(db.transaction(), document, now, action, name)
    except GoogleAPIError:
        raise HTTPException(503, "Firestore could not update the pet.") from None
    except ValueError as error:
        if not isinstance(error.__cause__, Aborted):
            raise

        raise HTTPException(503, "The pet was updated concurrently. Try again.") from None


@router.post(
    "",
    status_code=201,
    description="Create a pet for the authenticated account. Omit the body or name to use Nacho.",
    responses={
        400: malformed_body_response,
        409: error_response("The authenticated account already has a pet."),
        422: validation_error_response,
    },
)
def create_pet(
    account: Annotated[Account, Depends(current_account)],
    request: Request,
    response: Response,
    data: Annotated[
        CreatePet | None,
        Body(
            openapi_examples={
                "default": {"summary": "Use the default name", "value": {}},
                "custom": {"summary": "Choose a name", "value": {"name": "Luna"}},
            },
        ),
    ] = None,
) -> Pet:
    pet = Pet(
        name=data.name if data is not None else DEFAULT_PET_NAME,
        hunger=20,
        energy=80,
        hygiene=80,
        health=100,
        happiness=60,
        is_sleeping=False,
        last_simulated_at=datetime.now(UTC),
    )
    document = request.app.state.firebase.db.document("pets", account.uid)

    try:
        document.create(pet.model_dump(), retry=None, timeout=5)
    except AlreadyExists:
        raise HTTPException(409, "This account already has a pet.") from None
    except GoogleAPIError:
        raise HTTPException(503, "Firestore could not save the pet.") from None

    response.headers["Cache-Control"] = "no-store"
    return pet


@router.get("", responses={404: pet_not_found_response})
def get_pet(
    account: Annotated[Account, Depends(current_account)],
    request: Request,
    response: Response,
) -> Pet:
    pet = update_pet(request.app.state.firebase.db, account.uid)
    response.headers["Cache-Control"] = "no-store"
    return pet


@router.post(
    "/care",
    responses={
        400: malformed_body_response,
        404: pet_not_found_response,
        409: error_response("Playing requires the pet to be awake and have at least 15 energy."),
        422: validation_error_response,
    },
)
def care_for_pet(
    care: CareRequest,
    account: Annotated[Account, Depends(current_account)],
    request: Request,
    response: Response,
) -> Pet:
    pet = update_pet(request.app.state.firebase.db, account.uid, action=care.action)
    response.headers["Cache-Control"] = "no-store"
    return pet


@router.patch(
    "",
    responses={
        400: malformed_body_response,
        404: pet_not_found_response,
        422: validation_error_response,
    },
)
def rename_pet(
    data: RenamePet,
    account: Annotated[Account, Depends(current_account)],
    request: Request,
    response: Response,
) -> Pet:
    pet = update_pet(request.app.state.firebase.db, account.uid, name=data.name)
    response.headers["Cache-Control"] = "no-store"
    return pet


@router.get("/history", responses={404: pet_not_found_response})
def get_care_history(
    account: Annotated[Account, Depends(current_account)],
    request: Request,
    response: Response,
) -> list[CareEvent]:
    document = request.app.state.firebase.db.document("pets", account.uid)
    query = document.collection("history").order_by("applied_at", direction=Query.DESCENDING).limit(20)

    try:
        if not document.get(retry=None, timeout=5).exists:
            raise HTTPException(404, "This account does not have a pet.")

        events = [CareEvent.model_validate(event.to_dict()) for event in query.stream(retry=None, timeout=5)]
    except GoogleAPIError:
        raise HTTPException(503, "Firestore could not read the care history.") from None

    response.headers["Cache-Control"] = "no-store"
    return events
