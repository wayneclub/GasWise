"""Compatibility exports for the V2 module."""

from gaswise.modules.alerts.domain import policy as _impl

NeedState = _impl.NeedState
Confidence = _impl.Confidence
AlertAction = _impl.AlertAction
purchase_condition_key = _impl.purchase_condition_key
AlertSignal = _impl.AlertSignal
AlertDecision = _impl.AlertDecision
SmartAlertPolicy = _impl.SmartAlertPolicy
