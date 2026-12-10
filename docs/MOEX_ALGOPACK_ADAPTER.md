# Optional MOEX ALGOPACK adapter

`MoexAlgopackTransport` is an executable but disabled-by-default adapter for
the authenticated MOEX ALGOPACK endpoint. It is designed to be passed to the
existing `collect_pages` function and returns the original response bytes.

## Activation prerequisites

The adapter does **not** prove that a subscription or a proposed use of the
data is allowed. Before activation, record a non-secret evidence reference in
the source registry covering:

- the exact `apim.moex.com` endpoint and dataset;
- APIKEY/subscription scope and delay;
- allowed automated collection, local retention and derived-data use;
- redistribution or cloud-transfer restrictions;
- current schema, pagination and provider rate limits.

The token must be supplied through an ignored environment variable or a secret
manager. It must not be committed, printed, logged or pasted into a chat.

```python
import os

from bond_intelligence.infrastructure.market_data.iss_collector import (
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.moex_algopack_transport import (
    MoexAlgopackTransport,
)

endpoint = (
    "https://apim.moex.com/iss/history/engines/stock/"
    "markets/bonds/securities.json?iss.json=extended&iss.meta=off"
)
permission = SourcePermission(
    endpoint=endpoint,
    evidence="<approved non-secret agreement or ticket reference>",
)
fetch = MoexAlgopackTransport(
    endpoint,
    token=os.environ["MOEX_API_TOKEN"],
    permission=permission,
    policy=HttpPolicy(),
)

pages = collect_pages(
    fetch,
    key_columns=("SECID", "BOARDID", "TRADEDATE"),
)
```

The example is an integration shape only. It must not be run against a live
source until the permission evidence and current provider schema are approved.
The public test suite uses only synthetic sockets and never reads a real token.

## Safety properties

- only `https://apim.moex.com/iss/` endpoints are accepted;
- Bearer authentication is added in memory and never included in errors or
  public properties;
- `SourcePermission` is checked before creating a connection;
- the existing TLS hostname/certificate verification, timeout, bounded body
  read, retry, `Retry-After`, redirect rejection and raw-byte behavior remain
  active;
- an injected TLS context must still require certificate and hostname
  verification.

This adapter adds transport capability only. It does not implement subscription
management, token refresh, schema discovery, source licensing, Bronze
persistence or trading actions.
