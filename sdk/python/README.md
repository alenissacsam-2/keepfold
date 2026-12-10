# keepfold-client

A Python client for the Keepfold team server's REST API. Standard library only. Not published: use it from this repo.

```python
from keepfold_client import Client, KeepfoldError

c = Client("https://team.example.com:8443", token, ca_file="ca.pem")
hits = c.find("merger plan", limit=5)["hits"]
page = c.read("@hr/some-page")
c.add("note", "Q3 plan", space="hr")
```

Every method returns the tool's `result` object. A failed call raises `KeepfoldError(code, message, status)`.

The client refuses a base URL that is not `https`, unless the host is `localhost`, `127.0.0.1` or `::1`. It never follows a redirect, and the token is never in a `repr`, a `str` or an error message.

See `docs/TEAM.md`, section "REST API and SDKs".
