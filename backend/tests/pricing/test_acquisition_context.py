import pytest

from gaswise.domain.pricing.acquisition_context import (
    acquisition,
    acquisition_purpose,
    background_acquisition,
    collection_attempt,
    collection_egress_key,
    mandatory_acquisition,
)


def test_sets_only_given_fields_and_restores_them():
    with acquisition(background=True, purpose="city", attempt={}):
        assert background_acquisition.get() is True
        assert acquisition_purpose.get() == "city"
        assert collection_attempt.get() == {}
        assert collection_egress_key.get() == "foreground"
        assert mandatory_acquisition.get() is False
    assert background_acquisition.get() is False
    assert acquisition_purpose.get() == "demand"
    assert collection_attempt.get() is None


def test_false_and_none_are_real_values():
    with acquisition(background=True, mandatory=True), acquisition(mandatory=False, attempt=None):
        assert mandatory_acquisition.get() is False
        assert background_acquisition.get() is True
    assert mandatory_acquisition.get() is False


def test_restores_on_error():
    with pytest.raises(RuntimeError), acquisition(egress_key="job"):
        raise RuntimeError
    assert collection_egress_key.get() == "foreground"
