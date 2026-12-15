"""Compatibility exports for the V2 module."""

from gaswise.modules.alerts.application import alerts as _impl

AlertAuthorizationError = _impl.AlertAuthorizationError
AlertWatchLimitError = _impl.AlertWatchLimitError
SmartAlerts = _impl.SmartAlerts
