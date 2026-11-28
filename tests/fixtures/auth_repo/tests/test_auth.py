from app.auth.service import validate_token


def test_valid_token_authenticates() -> None:
    assert validate_token("tok-alice").authenticated
