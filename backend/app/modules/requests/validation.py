"""Validation helpers for versioned request form definitions and values.

These functions validate structure and values only. Services must still load the
exact template version within the active organization and authorize every related
record before persisting data.
"""

from __future__ import annotations

from datetime import date
from math import isfinite
from typing import Any, Mapping
from uuid import UUID

from pydantic import ValidationError

from app.modules.requests.schemas import (
    CheckboxField,
    DateField,
    FileField,
    FormDefinition,
    NumberField,
    SelectField,
    TextAreaField,
    TextField,
)


class FormDefinitionValidationError(ValueError):
    """A form definition is malformed or unsuitable for publication."""


class FormSubmissionValidationError(ValueError):
    """Submitted values do not conform to the selected published version."""


def _generic_validation_message(error: ValidationError) -> str:
    """Return validation locations without echoing any submitted input values."""
    locations = sorted(
        {
            ".".join(str(part) for part in item.get("loc", ()))
            for item in error.errors(include_input=False, include_url=False)
        }
    )
    if not locations:
        return "Form definition is invalid."
    return "Form definition is invalid at: " + ", ".join(locations)


def validate_form_definition(
    value: FormDefinition | Mapping[str, Any], *, require_fields: bool = False
) -> FormDefinition:
    """Parse and validate a form definition before draft storage/publication.

    Empty definitions are permitted for an in-progress draft. Pass
    ``require_fields=True`` when publishing a template version.
    """
    try:
        definition = (
            value
            if isinstance(value, FormDefinition)
            else FormDefinition.model_validate(value, strict=True)
        )
    except ValidationError as exc:
        raise FormDefinitionValidationError(_generic_validation_message(exc)) from None

    if require_fields and not definition.fields:
        raise FormDefinitionValidationError("A published form must contain fields.")
    return definition


def _fail(field_id: str, reason: str) -> None:
    # Never interpolate submitted values into errors; values can contain PII.
    raise FormSubmissionValidationError(f"Invalid value for form field '{field_id}': {reason}")


def _validate_one(field: Any, value: Any) -> Any:
    if isinstance(field, (TextField, TextAreaField)):
        if not isinstance(value, str):
            _fail(field.id, "a string is required")
        if field.min_length is not None and len(value) < field.min_length:
            _fail(field.id, "value is shorter than the configured minimum")
        if field.max_length is not None and len(value) > field.max_length:
            _fail(field.id, "value exceeds the configured maximum")
        return value

    if isinstance(field, NumberField):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            _fail(field.id, "a number is required")
        if isinstance(value, float) and not isfinite(value):
            _fail(field.id, "number must be finite")
        if field.minimum is not None and value < field.minimum:
            _fail(field.id, "number is below the configured minimum")
        if field.maximum is not None and value > field.maximum:
            _fail(field.id, "number exceeds the configured maximum")
        return value

    if isinstance(field, DateField):
        if not isinstance(value, str):
            _fail(field.id, "an ISO date string is required")
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            _fail(field.id, "an ISO date string is required")
        if parsed.isoformat() != value:
            _fail(field.id, "date must use YYYY-MM-DD format")
        return value

    if isinstance(field, SelectField):
        allowed = {option.value for option in field.options}
        if field.multiple:
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                _fail(field.id, "a list of option values is required")
            if len(value) != len(set(value)):
                _fail(field.id, "duplicate selections are not allowed")
            if any(item not in allowed for item in value):
                _fail(field.id, "selection contains an unknown option")
            if field.min_selections is not None and len(value) < field.min_selections:
                _fail(field.id, "selection count is below the configured minimum")
            if field.max_selections is not None and len(value) > field.max_selections:
                _fail(field.id, "selection count exceeds the configured maximum")
            return value
        if not isinstance(value, str) or value not in allowed:
            _fail(field.id, "a configured option value is required")
        return value

    if isinstance(field, CheckboxField):
        if not isinstance(value, bool):
            _fail(field.id, "a boolean is required")
        return value

    if isinstance(field, FileField):
        values = value if field.multiple else [value]
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            _fail(field.id, "attachment UUID values are required")
        if field.required and not values:
            _fail(field.id, "at least one attachment is required")
        if not field.multiple and len(values) != 1:
            _fail(field.id, "a single attachment UUID is required")
        if field.max_items is not None and len(values) > field.max_items:
            _fail(field.id, "attachment count exceeds the configured maximum")
        if len(values) != len(set(values)):
            _fail(field.id, "duplicate attachment references are not allowed")
        try:
            parsed_ids = [str(UUID(item)) for item in values]
        except (ValueError, AttributeError):
            _fail(field.id, "attachment values must be UUIDs")
        return parsed_ids if field.multiple else parsed_ids[0]

    # The field union is closed; this protects callers passing unexpected objects.
    raise FormSubmissionValidationError("Form contains an unsupported field type.")


def validate_submission_data(
    form_definition: FormDefinition | Mapping[str, Any],
    data: Mapping[str, Any],
    *,
    allow_missing_required_file_fields: bool = False,
) -> dict[str, Any]:
    """Validate values against the exact form definition supplied by the caller.

    The caller must obtain that definition from the request's immutable published
    template version, using a tenant-scoped query. File values are only UUID
    references; this function does not verify ownership, scan state, or storage.
    """
    definition = validate_form_definition(form_definition, require_fields=True)
    if not isinstance(data, Mapping) or any(not isinstance(key, str) for key in data):
        raise FormSubmissionValidationError("Submitted form data must be an object with string keys.")

    fields = {field.id: field for field in definition.fields}
    unexpected = set(data) - set(fields)
    if unexpected:
        raise FormSubmissionValidationError(
            "Submitted form contains unexpected field identifiers: "
            + ", ".join(sorted(unexpected))
        )

    missing = sorted(
        field.id
        for field in definition.fields
        if field.required
        and field.id not in data
        and not (allow_missing_required_file_fields and isinstance(field, FileField))
    )
    if missing:
        raise FormSubmissionValidationError(
            "Required form fields are missing: " + ", ".join(missing)
        )

    return {
        field_id: _validate_one(fields[field_id], value)
        for field_id, value in data.items()
    }
