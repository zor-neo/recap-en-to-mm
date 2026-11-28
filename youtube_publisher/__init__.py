"""Optional, standalone YouTube publishing layer for the Recap project.

Importing this package does not load OAuth, Google API, or MCP dependencies.
"""

from .manifest import ManifestValidationError, UploadManifest, load_manifest

__all__ = ["ManifestValidationError", "UploadManifest", "load_manifest"]
