import pytest

from src.domain.errors import InvalidInputError
from src.domain.value_objects.customer_id import CustomerId


def test_parse_normalizes_case_and_spaces():
    assert CustomerId.parse("  c-004 ").value == "C-004"


@pytest.mark.parametrize(
    "raw",
    ["", "C-", "C-12a", "T-1001", "C-1; DROP TABLE x", "' OR 1=1 --", "C-1234567890123"],
)
def test_rejects_anything_but_c_dash_digits(raw):
    with pytest.raises(InvalidInputError):
        CustomerId.parse(raw)
