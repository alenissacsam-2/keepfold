"""Python client for the Keepfold team server's REST API.

`Client(base_url, token)` calls the server; a failed call raises `KeepfoldError`. Standard library
only, so an AI agent or a script can use it without installing anything else. The token is sent in
one header and never appears in an exception, a repr or a log line (see `client.py`).
"""

from keepfold_client.client import Client, KeepfoldError

__all__ = ["Client", "KeepfoldError"]
