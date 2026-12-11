import pytest

from app.core.security import clear_revoked_tokens, reset_rate_limits


@pytest.fixture(autouse=True)
def _reset_auth_in_memory_stores():
    """Ensure single-process auth stores do not leak across independent test cases."""
    clear_revoked_tokens()
    reset_rate_limits()
    yield
    clear_revoked_tokens()
    reset_rate_limits()
