"""Listing URL rules surfaced as provider errors, shared by services and adapters."""

from gaswise.domain.ports import ProviderError
from gaswise.domain.validation.urls import validate_hertz_listing_url


def validate_listing_url(url):
    try:
        return validate_hertz_listing_url(url)
    except ValueError:
        raise ProviderError("hertz_invalid_listing_url") from None
