"""Missing or malformed permissions must never grant default privileges."""

import pytest

from app.core.security import get_user_permissions
from app.models.user import Role, User


@pytest.mark.parametrize("permissions", [None, {}, ["admin:users"], "admin:users", {"admin:users": "false"}])
def test_builtin_name_never_substitutes_for_explicit_grants(permissions):
    user = User(role=Role(name="admin", permissions=permissions))
    assert get_user_permissions(user) == []
