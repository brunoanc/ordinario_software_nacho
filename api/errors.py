from pydantic import BaseModel


class ErrorResponse(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationErrorResponse(BaseModel):
    detail: list[ValidationIssue]


def error_response(description: str) -> dict[str, str | type[ErrorResponse]]:
    return {"description": description, "model": ErrorResponse}


malformed_body_response = error_response("The server could not parse the request body.")

validation_error_response = {
    "description": "The request body does not match the expected format.",
    "model": ValidationErrorResponse,
}

bearer_auth_response_headers = {
    "WWW-Authenticate": {"schema": {"type": "string", "example": "Bearer"}},
}

invalid_session_response = {
    **error_response("The bearer token is missing, invalid, expired, or revoked."),
    "headers": bearer_auth_response_headers,
}
