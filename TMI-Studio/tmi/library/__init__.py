"""File library: content-addressed blobs, versions with checksums, folders, tags, per-bot
visibility, full-text search and thumbnails (spec section 8.10). Local filesystem storage;
another backend can implement the BlobStore interface."""

from .store import Library, LibraryError, FsBlobStore, default_library
from .api import create_router

__all__ = ["Library", "LibraryError", "FsBlobStore", "default_library", "create_router"]
