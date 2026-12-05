import pytest

from src.domain.errors import AccessDeniedError
from src.domain.value_objects.account_manager_id import AccountManagerId

OID = "44444444-4444-4444-4444-444444444444"


def test_parse_normalizes_case_and_spaces():
    assert AccountManagerId.parse(f"  {OID.upper()} ").value == OID


@pytest.mark.parametrize(
    "raw", ["", "am1@contoso.example", "' OR 1=1 --", f"{OID}x", "4444-4444", f"{OID} {OID}"]
)
def test_only_a_guid_is_an_account_manager_id(raw):
    with pytest.raises(AccessDeniedError):
        AccountManagerId.parse(raw)
