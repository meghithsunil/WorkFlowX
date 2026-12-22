import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Eye,
  Plus,
  Rocket,
  Save,
  Trash2,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

const FIELD_TYPES = [
  { value: "text", label: "Text" },
  { value: "textarea", label: "Textarea" },
  { value: "number", label: "Number" },
  { value: "date", label: "Date" },
  { value: "select", label: "Select" },
  { value: "checkbox", label: "Checkbox" },
  { value: "file", label: "File" },
];

const FIELD_ID_REGEX = /^[a-z][a-z0-9_]*$/;
const MIME_REGEX = /^[A-Za-z0-9.+-]+(?:\/[A-Za-z0-9.+*-]+)$/;

function createEmptyField(index) {
  return {
    id: `field_${index + 1}`,
    label: `Field ${index + 1}`,
    type: "text",
    required: false,
  };
}

function serializeField(field) {
  const base = {
    id: (field.id || "").trim(),
    label: (field.label || "").trim(),
    type: field.type,
    required: Boolean(field.required),
  };

  if (field.type === "text" || field.type === "textarea") {
    if (field.min_length !== "" && field.min_length !== undefined && field.min_length !== null) {
      base.min_length = Number(field.min_length);
    }
    if (field.max_length !== "" && field.max_length !== undefined && field.max_length !== null) {
      base.max_length = Number(field.max_length);
    }
  } else if (field.type === "number") {
    if (field.minimum !== "" && field.minimum !== undefined && field.minimum !== null) {
      base.minimum = Number(field.minimum);
    }
    if (field.maximum !== "" && field.maximum !== undefined && field.maximum !== null) {
      base.maximum = Number(field.maximum);
    }
  } else if (field.type === "select") {
    base.options = (field.options || []).map((opt) => ({
      value: (opt.value || "").trim(),
      label: (opt.label || "").trim(),
    }));
    base.multiple = Boolean(field.multiple);
    if (base.multiple) {
      if (
        field.min_selections !== "" &&
        field.min_selections !== undefined &&
        field.min_selections !== null
      ) {
        base.min_selections = Number(field.min_selections);
      }
      if (
        field.max_selections !== "" &&
        field.max_selections !== undefined &&
        field.max_selections !== null
      ) {
        base.max_selections = Number(field.max_selections);
      }
    }
  } else if (field.type === "file") {
    base.multiple = Boolean(field.multiple);
    if (field.max_items !== "" && field.max_items !== undefined && field.max_items !== null) {
      base.max_items = Number(field.max_items);
    }
    if (Array.isArray(field.allowed_mime_types) && field.allowed_mime_types.length > 0) {
      base.allowed_mime_types = field.allowed_mime_types;
    }
  }

  return base;
}

function validateFields(fields) {
  const seenIds = new Set();
  for (let i = 0; i < fields.length; i += 1) {
    const f = fields[i];
    const id = (f.id || "").trim();
    const label = (f.label || "").trim();
    if (!FIELD_ID_REGEX.test(id)) {
      return `Field #${i + 1}: ID "${id}" must start with a lowercase letter and contain only lowercase letters, digits, or underscores.`;
    }
    if (seenIds.has(id)) {
      return `Duplicate field ID "${id}". Field IDs must be unique.`;
    }
    seenIds.add(id);
    if (!label) {
      return `Field "${id}": Label must not be blank.`;
    }

    if (f.type === "text" || f.type === "textarea") {
      const hasMin = f.min_length !== undefined && f.min_length !== null && f.min_length !== "";
      const hasMax = f.max_length !== undefined && f.max_length !== null && f.max_length !== "";
      const minVal = hasMin ? Number(f.min_length) : null;
      const maxVal = hasMax ? Number(f.max_length) : null;
      if (hasMin && (!Number.isInteger(minVal) || minVal < 0)) {
        return `Field "${id}": min_length must be a non-negative integer.`;
      }
      if (hasMax && (!Number.isInteger(maxVal) || maxVal < 1)) {
        return `Field "${id}": max_length must be an integer >= 1.`;
      }
      if (minVal !== null && maxVal !== null && minVal > maxVal) {
        return `Field "${id}": min_length cannot exceed max_length.`;
      }
    } else if (f.type === "number") {
      const hasMin = f.minimum !== undefined && f.minimum !== null && f.minimum !== "";
      const hasMax = f.maximum !== undefined && f.maximum !== null && f.maximum !== "";
      const minVal = hasMin ? Number(f.minimum) : null;
      const maxVal = hasMax ? Number(f.maximum) : null;
      if (hasMin && !Number.isFinite(minVal)) {
        return `Field "${id}": minimum must be a finite number.`;
      }
      if (hasMax && !Number.isFinite(maxVal)) {
        return `Field "${id}": maximum must be a finite number.`;
      }
      if (minVal !== null && maxVal !== null && minVal > maxVal) {
        return `Field "${id}": minimum cannot exceed maximum.`;
      }
    } else if (f.type === "select") {
      const opts = f.options || [];
      if (opts.length === 0) {
        return `Field "${id}": Select fields require at least one option.`;
      }
      const seenValues = new Set();
      for (const opt of opts) {
        const val = (opt.value || "").trim();
        const lbl = (opt.label || "").trim();
        if (!val || !lbl) {
          return `Field "${id}": Every select option requires a non-blank value and label.`;
        }
        if (seenValues.has(val)) {
          return `Field "${id}": Select option value "${val}" is duplicated.`;
        }
        seenValues.add(val);
      }
      if (f.multiple) {
        const hasMin =
          f.min_selections !== undefined && f.min_selections !== null && f.min_selections !== "";
        const hasMax =
          f.max_selections !== undefined && f.max_selections !== null && f.max_selections !== "";
        const minSel = hasMin ? Number(f.min_selections) : null;
        const maxSel = hasMax ? Number(f.max_selections) : null;
        if (minSel !== null && maxSel !== null && minSel > maxSel) {
          return `Field "${id}": min_selections cannot exceed max_selections.`;
        }
      }
    } else if (f.type === "file") {
      const hasMax = f.max_items !== undefined && f.max_items !== null && f.max_items !== "";
      const maxItems = hasMax ? Number(f.max_items) : null;
      if (maxItems !== null && (!Number.isInteger(maxItems) || maxItems < 1 || maxItems > 20)) {
        return `Field "${id}": max_items must be an integer between 1 and 20.`;
      }
      if (!f.multiple && maxItems !== null && maxItems > 1) {
        return `Field "${id}": max_items > 1 requires multiple=true.`;
      }
      if (Array.isArray(f.allowed_mime_types)) {
        const seenMimes = new Set();
        for (const m of f.allowed_mime_types) {
          if (!MIME_REGEX.test(m)) {
            return `Field "${id}": Invalid MIME type "${m}".`;
          }
          if (seenMimes.has(m)) {
            return `Field "${id}": Duplicate MIME type "${m}".`;
          }
          seenMimes.add(m);
        }
      }
    }
  }
  return "";
}

export default function FormBuilderPanel({ template, onPublished }) {
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [fields, setFields] = useState([]);
  const [showPreview, setShowPreview] = useState(false);
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const loadVersions = useCallback(
    async (preferVersionId = "") => {
      if (!template?.id) {
        setVersions([]);
        setSelectedVersionId("");
        setFields([]);
        return;
      }
      setLoading(true);
      setError("");
      try {
        const res = await apiClient.get(
          `/organization/request-templates/${template.id}/versions`
        );
        const list = Array.isArray(res.data) ? res.data : [];
        setVersions(list);
        const target =
          list.find((v) => v.id === preferVersionId) ||
          list.find((v) => v.status === "DRAFT") ||
          list[0] ||
          null;
        setSelectedVersionId(target?.id || "");
        setFields(
          Array.isArray(target?.form_definition?.fields)
            ? structuredClone(target.form_definition.fields)
            : []
        );
      } catch (err) {
        setError(extractApiError(err, "Failed to load template versions."));
      } finally {
        setLoading(false);
      }
    },
    [template?.id]
  );

  useEffect(() => {
    setSuccess("");
    setShowPreview(false);
    loadVersions();
  }, [loadVersions]);

  useEffect(() => {
    if (!confirmPublish || saving) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setConfirmPublish(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmPublish, saving]);

  const selectedVersion = versions.find((v) => v.id === selectedVersionId) || null;
  const isDraft = selectedVersion?.status === "DRAFT";

  const selectVersion = (version) => {
    setSelectedVersionId(version.id);
    setFields(
      Array.isArray(version?.form_definition?.fields)
        ? structuredClone(version.form_definition.fields)
        : []
    );
    setError("");
    setSuccess("");
  };

  const handleCreateDraft = async () => {
    if (!template?.id) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      const seedFields = fields.map(serializeField);
      const validationMsg = validateFields(seedFields);
      const payloadFields = validationMsg ? [] : seedFields;
      const res = await apiClient.post(
        `/organization/request-templates/${template.id}/versions`,
        { form_definition: { fields: payloadFields } }
      );
      setSuccess(`Draft v${res.data.version_number} created.`);
      await loadVersions(res.data.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to create draft version."));
    } finally {
      setSaving(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!template?.id || !selectedVersion || !isDraft) return;
    const serialized = fields.map(serializeField);
    const validationMsg = validateFields(serialized);
    if (validationMsg) {
      setError(validationMsg);
      return;
    }

    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(
        `/organization/request-templates/${template.id}/versions/${selectedVersion.id}`,
        { form_definition: { fields: serialized } }
      );
      setSuccess(`Draft v${selectedVersion.version_number} saved.`);
      await loadVersions(selectedVersion.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to save draft version."));
    } finally {
      setSaving(false);
    }
  };

  const handlePublish = async () => {
    if (!template?.id || !selectedVersion || !isDraft) return;
    const serialized = fields.map(serializeField);
    const validationMsg = validateFields(serialized);
    if (validationMsg) {
      setConfirmPublish(false);
      setError(validationMsg);
      return;
    }

    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(
        `/organization/request-templates/${template.id}/versions/${selectedVersion.id}`,
        { form_definition: { fields: serialized } }
      );
      await apiClient.post(
        `/organization/request-templates/${template.id}/versions/${selectedVersion.id}/publish`,
        {}
      );
      setConfirmPublish(false);
      setSuccess(`Version v${selectedVersion.version_number} published.`);
      await loadVersions(selectedVersion.id);
      if (onPublished) onPublished();
    } catch (err) {
      setConfirmPublish(false);
      setError(extractApiError(err, "Failed to publish template version."));
    } finally {
      setSaving(false);
    }
  };

  const addField = () => {
    setFields((prev) => [...prev, createEmptyField(prev.length)]);
  };

  const updateField = (idx, patch) => {
    setFields((prev) =>
      prev.map((item, i) => {
        if (i !== idx) return item;
        const next = { ...item, ...patch };
        if (patch.type && patch.type !== item.type) {
          const base = {
            id: next.id,
            label: next.label,
            type: patch.type,
            required: Boolean(next.required),
          };
          if (patch.type === "select") {
            base.options = [{ value: "option_1", label: "Option 1" }];
            base.multiple = false;
          } else if (patch.type === "file") {
            base.multiple = false;
          }
          return base;
        }
        return next;
      })
    );
  };

  const moveField = (idx, direction) => {
    const target = idx + direction;
    if (target < 0 || target >= fields.length) return;
    setFields((prev) => {
      const next = [...prev];
      [next[idx], next[target]] = [next[target], next[idx]];
      return next;
    });
  };

  const removeField = (idx) => {
    setFields((prev) => prev.filter((_, i) => i !== idx));
  };

  if (!template) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
        Select or create a request template to configure its form versions.
      </div>
    );
  }

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-5 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            {template.name} — Form Builder
          </h2>
          <p className="text-xs text-slate-500">Slug: {template.slug}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowPreview((p) => !p)}
            disabled={!selectedVersion}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
          >
            <Eye className="w-3.5 h-3.5" />
            {showPreview ? "Back to Builder" : "Preview Form"}
          </button>
          <button
            type="button"
            onClick={handleCreateDraft}
            disabled={saving}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-xs font-medium text-white disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" />
            New Draft Version
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {success && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 flex items-center gap-2 text-xs text-emerald-700">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{success}</span>
        </div>
      )}

      {loading ? (
        <p className="text-sm text-slate-500">Loading versions...</p>
      ) : versions.length === 0 ? (
        <div className="p-6 rounded-lg bg-slate-50 border border-slate-200 text-center text-sm text-slate-600">
          No template versions yet. Click <strong>New Draft Version</strong> to design the form.
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {versions.map((v) => (
              <button
                key={v.id}
                type="button"
                onClick={() => selectVersion(v)}
                className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium border ${
                  v.id === selectedVersionId
                    ? "bg-brand-aqua-soft border-brand-aqua text-brand-ocean"
                    : "bg-white border-surface-line text-ink hover:bg-surface-canvas"
                }`}
              >
                <span>v{v.version_number}</span>
                <span
                  className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                    v.status === "PUBLISHED"
                      ? "bg-emerald-100 text-emerald-700"
                      : "bg-amber-100 text-amber-700"
                  }`}
                >
                  {v.status}
                </span>
              </button>
            ))}
          </div>

          {showPreview ? (
            <div className="p-5 rounded-xl border border-slate-200 bg-slate-50 space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-900">
                  Form Preview (v{selectedVersion?.version_number})
                </h3>
                <span className="text-xs text-slate-500">{fields.length} field(s)</span>
              </div>
              {fields.length === 0 ? (
                <p className="text-xs text-slate-500">No fields configured in this version.</p>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {fields.map((field, idx) => (
                    <PreviewField key={`${field.id}-${idx}`} field={field} />
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-slate-500">
                  {isDraft
                    ? "Editing draft version. Save changes or publish when ready."
                    : "Published versions are immutable. Create a new draft version to make changes."}
                </p>
                {isDraft && (
                  <button
                    type="button"
                    onClick={addField}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Add Field
                  </button>
                )}
              </div>

              {fields.length === 0 ? (
                <div className="p-6 rounded-lg border border-dashed border-slate-300 text-center text-xs text-slate-500">
                  No fields added yet.
                </div>
              ) : (
                <div className="space-y-3">
                  {fields.map((field, idx) => (
                    <div
                      key={idx}
                      className="p-4 rounded-xl border border-slate-200 bg-slate-50 space-y-3"
                    >
                      <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                        <div>
                          <label className="block text-[11px] font-medium text-slate-600 mb-1">
                            Field ID
                          </label>
                          <input
                            type="text"
                            disabled={!isDraft}
                            value={field.id || ""}
                            onChange={(e) => updateField(idx, { id: e.target.value })}
                            placeholder="leave_days"
                            className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] font-medium text-slate-600 mb-1">
                            Label
                          </label>
                          <input
                            type="text"
                            disabled={!isDraft}
                            value={field.label || ""}
                            onChange={(e) => updateField(idx, { label: e.target.value })}
                            placeholder="Leave Days"
                            className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] font-medium text-slate-600 mb-1">
                            Type
                          </label>
                          <select
                            disabled={!isDraft}
                            value={field.type}
                            onChange={(e) => updateField(idx, { type: e.target.value })}
                            className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                          >
                            {FIELD_TYPES.map((t) => (
                              <option key={t.value} value={t.value}>
                                {t.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="flex items-end justify-between gap-2">
                          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 pb-1.5">
                            <input
                              type="checkbox"
                              disabled={!isDraft}
                              checked={Boolean(field.required)}
                              onChange={(e) =>
                                updateField(idx, { required: e.target.checked })
                              }
                            />
                            Required
                          </label>
                          {isDraft && (
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => moveField(idx, -1)}
                                disabled={idx === 0}
                                className="p-2 sm:p-1.5 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-40"
                                title="Move up"
                                aria-label="Move field up"
                              >
                                <ArrowUp className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                              </button>
                              <button
                                type="button"
                                onClick={() => moveField(idx, 1)}
                                disabled={idx === fields.length - 1}
                                className="p-2 sm:p-1.5 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-40"
                                title="Move down"
                                aria-label="Move field down"
                              >
                                <ArrowDown className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                              </button>
                              <button
                                type="button"
                                onClick={() => removeField(idx)}
                                className="p-2 sm:p-1.5 rounded border border-rose-200 bg-white hover:bg-rose-50 text-rose-600"
                                title="Remove field"
                                aria-label="Remove field"
                              >
                                <Trash2 className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                              </button>
                            </div>
                          )}
                        </div>
                      </div>

                      {(field.type === "text" || field.type === "textarea") && (
                        <div className="grid grid-cols-2 gap-3">
                          <div>
                            <label className="block text-[11px] font-medium text-slate-600 mb-1">
                              Min Length
                            </label>
                            <input
                              type="number"
                              disabled={!isDraft}
                              value={field.min_length ?? ""}
                              onChange={(e) =>
                                updateField(idx, { min_length: e.target.value })
                              }
                              className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-600 mb-1">
                              Max Length
                            </label>
                            <input
                              type="number"
                              disabled={!isDraft}
                              value={field.max_length ?? ""}
                              onChange={(e) =>
                                updateField(idx, { max_length: e.target.value })
                              }
                              className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                            />
                          </div>
                        </div>
                      )}

                      {field.type === "number" && (
                        <div className="grid grid-cols-2 gap-3">
                          <div>
                            <label className="block text-[11px] font-medium text-slate-600 mb-1">
                              Minimum
                            </label>
                            <input
                              type="number"
                              step="any"
                              disabled={!isDraft}
                              value={field.minimum ?? ""}
                              onChange={(e) => updateField(idx, { minimum: e.target.value })}
                              className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-600 mb-1">
                              Maximum
                            </label>
                            <input
                              type="number"
                              step="any"
                              disabled={!isDraft}
                              value={field.maximum ?? ""}
                              onChange={(e) => updateField(idx, { maximum: e.target.value })}
                              className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                            />
                          </div>
                        </div>
                      )}

                      {field.type === "select" && (
                        <div className="space-y-2 border-t border-slate-200 pt-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-[11px] font-medium text-slate-600">
                              Options
                            </span>
                            <div className="flex items-center gap-3">
                              <label className="inline-flex items-center gap-1 text-xs text-slate-700">
                                <input
                                  type="checkbox"
                                  disabled={!isDraft}
                                  checked={Boolean(field.multiple)}
                                  onChange={(e) =>
                                    updateField(idx, { multiple: e.target.checked })
                                  }
                                />
                                Allow multiple
                              </label>
                              {isDraft && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    updateField(idx, {
                                      options: [
                                        ...(field.options || []),
                                        {
                                          value: `option_${(field.options?.length || 0) + 1}`,
                                          label: `Option ${(field.options?.length || 0) + 1}`,
                                        },
                                      ],
                                    })
                                  }
                                  className="text-xs text-brand-aqua hover:underline font-medium"
                                >
                                  + Add option
                                </button>
                              )}
                            </div>
                          </div>
                          {(field.options || []).map((opt, optIdx) => (
                            <div key={optIdx} className="grid grid-cols-1 sm:grid-cols-5 gap-2">
                              <input
                                type="text"
                                disabled={!isDraft}
                                value={opt.value || ""}
                                placeholder="value"
                                onChange={(e) => {
                                  const nextOpts = [...(field.options || [])];
                                  nextOpts[optIdx] = { ...opt, value: e.target.value };
                                  updateField(idx, { options: nextOpts });
                                }}
                                className="col-span-2 px-2 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                              />
                              <input
                                type="text"
                                disabled={!isDraft}
                                value={opt.label || ""}
                                placeholder="label"
                                onChange={(e) => {
                                  const nextOpts = [...(field.options || [])];
                                  nextOpts[optIdx] = { ...opt, label: e.target.value };
                                  updateField(idx, { options: nextOpts });
                                }}
                                className="col-span-2 px-2 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                              />
                              {isDraft && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    updateField(idx, {
                                      options: (field.options || []).filter(
                                        (_, j) => j !== optIdx
                                      ),
                                    })
                                  }
                                  className="text-xs text-rose-600 hover:underline"
                                >
                                  Remove
                                </button>
                              )}
                            </div>
                          ))}
                          {field.multiple && (
                            <div className="grid grid-cols-2 gap-3 pt-1">
                              <input
                                type="number"
                                disabled={!isDraft}
                                placeholder="min_selections"
                                value={field.min_selections ?? ""}
                                onChange={(e) =>
                                  updateField(idx, { min_selections: e.target.value })
                                }
                                className="px-2 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                              />
                              <input
                                type="number"
                                disabled={!isDraft}
                                placeholder="max_selections"
                                value={field.max_selections ?? ""}
                                onChange={(e) =>
                                  updateField(idx, { max_selections: e.target.value })
                                }
                                className="px-2 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                              />
                            </div>
                          )}
                        </div>
                      )}

                      {field.type === "file" && (
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 border-t border-slate-200 pt-2">
                          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
                            <input
                              type="checkbox"
                              disabled={!isDraft}
                              checked={Boolean(field.multiple)}
                              onChange={(e) =>
                                updateField(idx, { multiple: e.target.checked })
                              }
                            />
                            Allow multiple files
                          </label>
                          <input
                            type="number"
                            disabled={!isDraft}
                            placeholder="max_items (1-20)"
                            value={field.max_items ?? ""}
                            onChange={(e) =>
                              updateField(idx, { max_items: e.target.value })
                            }
                            className="px-2.5 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                          />
                          <input
                            type="text"
                            disabled={!isDraft}
                            placeholder="MIME types (comma-separated)"
                            value={(field.allowed_mime_types || []).join(", ")}
                            onChange={(e) =>
                              updateField(idx, {
                                allowed_mime_types: e.target.value
                                  .split(",")
                                  .map((s) => s.trim())
                                  .filter(Boolean),
                              })
                            }
                            className="px-2.5 py-1 border border-slate-300 rounded text-xs bg-white disabled:bg-slate-100"
                          />
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {isDraft && (
                <div className="flex flex-wrap justify-end gap-2 pt-2 border-t border-slate-200">
                  <button
                    type="button"
                    onClick={handleSaveDraft}
                    disabled={saving}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
                  >
                    <Save className="w-3.5 h-3.5" />
                    {saving ? "Saving..." : "Save Draft"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmPublish(true)}
                    disabled={saving}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white disabled:opacity-50"
                  >
                    <Rocket className="w-3.5 h-3.5" />
                    Publish Version
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {confirmPublish && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="form-publish-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl p-5 sm:p-6 space-y-4">
            <h3
              id="form-publish-confirm-title"
              className="text-base font-semibold text-slate-900"
            >
              Confirm Template Version Publish
            </h3>
            <p className="text-sm text-slate-600">
              Publish <strong>{template.name}</strong> v{selectedVersion?.version_number}?
              Published versions are immutable and become available to employees.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => setConfirmPublish(false)}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={handlePublish}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white disabled:opacity-50"
              >
                {saving ? "Publishing..." : "Confirm Publish"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function PreviewField({ field }) {
  return (
    <div className={field.type === "textarea" ? "md:col-span-2" : ""}>
      <label className="block text-xs font-medium text-slate-700 mb-1">
        {field.label || field.id}
        {field.required && <span className="text-rose-500"> *</span>}
      </label>
      {field.type === "textarea" ? (
        <textarea
          rows={3}
          disabled
          placeholder="Text area preview"
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
        />
      ) : field.type === "select" ? (
        <select
          multiple={Boolean(field.multiple)}
          disabled
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
        >
          {(field.options || []).map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      ) : field.type === "checkbox" ? (
        <label className="inline-flex items-center gap-2 text-xs text-slate-600">
          <input type="checkbox" disabled />
          <span>Checked / Unchecked</span>
        </label>
      ) : field.type === "file" ? (
        <div className="px-3 py-2 border border-dashed border-slate-300 rounded-lg text-xs text-slate-500 bg-white">
          File attachment ({field.multiple ? `up to ${field.max_items || 1} files` : "single file"})
        </div>
      ) : (
        <input
          type={field.type}
          disabled
          placeholder={`${field.type} preview`}
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
        />
      )}
    </div>
  );
}
