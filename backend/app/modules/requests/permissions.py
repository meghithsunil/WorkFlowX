"""Request-management permission catalog entries and Owner defaults."""

REQUEST_PERMISSION_DEFINITIONS = (
    ("requests.read.department", "Read requests for assigned departments."),
    ("requests.comment.department", "Comment on requests for assigned departments."),
    (
        "requests.attachments.read.department",
        "Download clean attachments for assigned departments.",
    ),
    ("requests.read.all", "Read all requests in the organization."),
    ("requests.comment.all", "Comment on any request in the organization."),
    (
        "requests.attachments.read.all",
        "Download clean attachments for any organization request.",
    ),
    ("requests.cancel", "Cancel requests in the organization."),
    ("request_types.manage", "Create and manage organization request types."),
    (
        "request_templates.manage",
        "Create, version, publish, and deactivate request templates.",
    ),
)
