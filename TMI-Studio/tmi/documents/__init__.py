"""Universal file intelligence and deliverable creation (free, local).

    readers   read/extract any supported file (PDF, Office, data, text, ZIP, media metadata)
    archive   ZIP listing and guarded extraction
    compare   text and table diffs
    creators  validated, versioned Word/Excel/PowerPoint/PDF/Markdown/CSV/JSON deliverables
    convert   format conversion between those
    tools     TOOLS list for agents (doc_read, doc_extract_tables, doc_compare, doc_create_*, doc_convert)
"""

from tmi.documents.common import DocumentError, list_deliverables  # noqa: F401
