from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.auth import router as auth_router
from api.firebase import connect_firebase
from api.pets import router as pet_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    with connect_firebase() as firebase:
        app.state.firebase = firebase
        yield


app = FastAPI(title="Nacho API", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(pet_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError):
    # Validation errors can contain the submitted password.
    details = [
        {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
        for item in error.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})
