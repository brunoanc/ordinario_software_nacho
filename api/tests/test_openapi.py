from api.main import app


def test_openapi_documents_error_responses():
    spec = app.openapi()
    expected = {
        ("post", "/auth/register"): {400, 409, 422, 429, 502, 503},
        ("post", "/auth/login"): {400, 401, 422, 429, 502, 503},
        ("get", "/auth/me"): {401, 503},
        ("post", "/auth/logout"): {401, 503},
        ("post", "/pet"): {400, 401, 409, 422, 503},
        ("get", "/pet"): {401, 404, 503},
        ("patch", "/pet"): {400, 401, 404, 422, 503},
        ("post", "/pet/care"): {400, 401, 404, 409, 422, 503},
        ("get", "/pet/history"): {401, 404, 503},
        ("get", "/health"): set(),
    }

    for (method, path), errors in expected.items():
        responses = spec["paths"][path][method]["responses"]
        assert {int(code) for code in responses if int(code) >= 400} == errors
        for status in errors:
            assert responses[str(status)]["content"]["application/json"]["schema"]

    creation = spec["paths"]["/pet"]["post"]
    assert not creation["requestBody"].get("required", False)
    assert "WWW-Authenticate" in creation["responses"]["401"]["headers"]
    assert creation["responses"]["422"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ValidationErrorResponse",
    }
    create_pet = spec["components"]["schemas"]["CreatePet"]
    assert "name" not in create_pet.get("required", [])
    name = create_pet["properties"]["name"]
    assert (name["default"], name["minLength"], name["maxLength"]) == ("Nacho", 1, 30)
