from __future__ import annotations

import unittest

from pydantic import ValidationError

from app.modules.requests.schemas import (
    BusinessRequestCreate,
    FormDefinition,
    RequestCommentCreate,
    RequestTypeCreate,
    TemplateVersionDraftCreate,
    TemplateVersionPublishRequest,
)
from app.modules.requests.validation import (
    FormDefinitionValidationError,
    FormSubmissionValidationError,
    validate_form_definition,
    validate_submission_data,
)


def definition(fields: list[dict]) -> FormDefinition:
    return validate_form_definition({"fields": fields}, require_fields=True)


class FormDefinitionValidationTests(unittest.TestCase):
    def test_valid_controlled_field_types(self) -> None:
        value = definition(
            [
                {"id": "summary", "label": "Summary", "type": "text", "required": True},
                {"id": "details", "label": "Details", "type": "textarea"},
                {"id": "amount", "label": "Amount", "type": "number", "minimum": 0},
                {"id": "needed_by", "label": "Needed by", "type": "date"},
                {
                    "id": "category",
                    "label": "Category",
                    "type": "select",
                    "options": [{"value": "travel", "label": "Travel"}],
                },
                {"id": "urgent", "label": "Urgent", "type": "checkbox"},
                {"id": "evidence", "label": "Evidence", "type": "file"},
            ]
        )
        self.assertEqual(len(value.fields), 7)

    def test_empty_draft_allowed_but_not_publishable(self) -> None:
        self.assertEqual(validate_form_definition({"fields": []}).fields, [])
        with self.assertRaises(FormDefinitionValidationError):
            validate_form_definition({"fields": []}, require_fields=True)

    def test_duplicate_identifiers_and_malformed_fields_rejected(self) -> None:
        fields = [
            {"id": "same", "label": "One", "type": "text"},
            {"id": "same", "label": "Two", "type": "checkbox"},
        ]
        with self.assertRaises(FormDefinitionValidationError):
            validate_form_definition({"fields": fields})
        with self.assertRaises(FormDefinitionValidationError):
            validate_form_definition({"fields": [{"id": "Bad ID", "label": "Bad", "type": "text"}]})
        with self.assertRaises(FormDefinitionValidationError):
            validate_form_definition({"fields": [{"id": "name", "label": "Name", "type": "unknown"}]})

    def test_bounds_and_option_constraints_rejected(self) -> None:
        invalid = [
            {"id": "text", "label": "Text", "type": "text", "min_length": 8, "max_length": 2},
            {"id": "amount", "label": "Amount", "type": "number", "minimum": 9, "maximum": 1},
            {
                "id": "choice",
                "label": "Choice",
                "type": "select",
                "options": [{"value": "a", "label": "A"}, {"value": "a", "label": "Again"}],
            },
        ]
        for field in invalid:
            with self.subTest(field=field["id"]), self.assertRaises(FormDefinitionValidationError):
                validate_form_definition({"fields": [field]})

    def test_validation_error_does_not_echo_untrusted_values(self) -> None:
        secret_marker = "private-customer-data-marker"
        with self.assertRaises(FormDefinitionValidationError) as caught:
            validate_form_definition({"fields": [{"id": secret_marker, "label": "X", "type": "bad"}]})
        self.assertNotIn(secret_marker, str(caught.exception))


class FormSubmissionValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.form = definition(
            [
                {"id": "summary", "label": "Summary", "type": "text", "required": True, "max_length": 20},
                {"id": "amount", "label": "Amount", "type": "number", "minimum": 0, "maximum": 100},
                {"id": "date", "label": "Date", "type": "date"},
                {
                    "id": "kind",
                    "label": "Kind",
                    "type": "select",
                    "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}],
                },
                {"id": "confirmed", "label": "Confirmed", "type": "checkbox"},
                {
                    "id": "tags",
                    "label": "Tags",
                    "type": "select",
                    "multiple": True,
                    "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}],
                    "max_selections": 2,
                },
            ]
        )

    def test_valid_submission_is_returned(self) -> None:
        submitted = {
            "summary": "Laptop request",
            "amount": 42,
            "date": "2026-12-15",
            "kind": "a",
            "confirmed": False,
            "tags": ["a", "b"],
        }
        self.assertEqual(validate_submission_data(self.form, submitted), submitted)

    def test_missing_required_and_unexpected_fields_rejected(self) -> None:
        with self.assertRaisesRegex(FormSubmissionValidationError, "Required"):
            validate_submission_data(self.form, {"amount": 4})
        with self.assertRaisesRegex(FormSubmissionValidationError, "unexpected"):
            validate_submission_data(self.form, {"summary": "ok", "other": "value"})

    def test_strict_types_and_constraints_rejected(self) -> None:
        bad_submissions = [
            {"summary": "ok", "amount": True},
            {"summary": "ok", "amount": 101},
            {"summary": "x" * 21},
            {"summary": "ok", "date": "15-12-2026"},
            {"summary": "ok", "kind": "not-an-option"},
            {"summary": "ok", "confirmed": 1},
            {"summary": "ok", "tags": ["a", "a"]},
        ]
        for data in bad_submissions:
            with self.subTest(data=data), self.assertRaises(FormSubmissionValidationError):
                validate_submission_data(self.form, data)

    def test_file_values_are_only_uuid_references(self) -> None:
        file_form = definition(
            [{"id": "proof", "label": "Proof", "type": "file", "required": True}]
        )
        valid_uuid = "d9428888-122b-11e1-b85c-61cd3cbb3210"
        self.assertEqual(validate_submission_data(file_form, {"proof": valid_uuid})["proof"], valid_uuid)
        with self.assertRaises(FormSubmissionValidationError):
            validate_submission_data(file_form, {"proof": "not-a-uuid"})

    def test_submission_errors_do_not_echo_values(self) -> None:
        marker = "private-form-value-marker"
        with self.assertRaises(FormSubmissionValidationError) as caught:
            validate_submission_data(self.form, {"summary": marker, "amount": "secret"})
        self.assertNotIn(marker, str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))


class RequestSchemaBoundaryTests(unittest.TestCase):
    def test_client_schemas_reject_server_owned_fields(self) -> None:
        with self.assertRaises(ValidationError):
            RequestTypeCreate(code="travel", name="Travel", organization_id="d9428888-122b-11e1-b85c-61cd3cbb3210")
        with self.assertRaises(ValidationError):
            BusinessRequestCreate(
                template_version_id="d9428888-122b-11e1-b85c-61cd3cbb3210",
                title="Request",
                organization_id="d9428888-122b-11e1-b85c-61cd3cbb3210",
                status="SUBMITTED",
            )

    def test_server_publication_fields_are_not_accepted(self) -> None:
        with self.assertRaises(ValidationError):
            TemplateVersionDraftCreate(
                form_definition={"fields": []}, published_at="2026-12-15T00:00:00Z"
            )
        with self.assertRaises(ValidationError):
            TemplateVersionPublishRequest(status="PUBLISHED", published_at="2026-12-15T00:00:00Z")

    def test_comment_body_is_nonblank_and_strict(self) -> None:
        with self.assertRaises(ValidationError):
            RequestCommentCreate(body="   ")
        with self.assertRaises(ValidationError):
            RequestCommentCreate(body=123)


if __name__ == "__main__":
    unittest.main()
