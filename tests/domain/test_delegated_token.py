import pytest

from src.domain.errors import AccessDeniedError
from src.domain.value_objects.delegated_token import DelegatedToken


def test_hides_the_value_in_repr_and_str():
    token = DelegatedToken("eyJ.secret.value")

    assert "secret" not in repr(token)
    assert str(token) == "<redacted>"
    assert token.value == "eyJ.secret.value"


@pytest.mark.parametrize("raw", ["", "has space", "line\nbreak"])
def test_rejects_empty_or_malformed_values(raw):
    with pytest.raises(AccessDeniedError):
        DelegatedToken(raw)
