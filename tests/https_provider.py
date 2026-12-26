"""Check hosted source validation and optional session credentials."""

import json
from pathlib import Path
import tempfile

from hosted_chat import KEY, MODEL, hosted_fixture, probe_input
from smoke import bridge, serve


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-https-provider-") as folder:
        root = Path(folder)
        profile = root / "profile"
        with hosted_fixture(root) as (endpoint, calls, _server_names):
            url = f"https://localhost:{endpoint}/chat/v1"
            trust = {"ANTIMATTER_CA_FILE": str(root / "root.pem")}
            source = {
                **probe_input(url + "/", key=""),
                "id": "compatible-fixture",
                "name": "Compatible fixture",
                "kind": "openai-compatible",
                "models": [{"id": MODEL, "name": "Fixture model"}],
            }

            with serve(profile, trust) as port:
                for bad in [
                    {**probe_input(url), "baseUrl": url.replace("localhost", "user@localhost")},
                    {**probe_input(url), "baseUrl": url + "#fragment"},
                    {**probe_input(url), "baseUrl": url + "?query=1"},
                    {**probe_input(url), "baseUrl": url + "/%2e%2e"},
                    {**probe_input(url), "baseUrl": url + "/" + KEY},
                    {**probe_input(url), "baseUrl": url.replace("localhost", "127.1")},
                    {**probe_input(url), "baseUrl": url.replace("localhost", "0x7f.0.0.1")},
                    {**probe_input(url), "apiKey": "invalid\r\nheader"},
                    {**probe_input(url), "protocol": "unsupported-connector"},
                ]:
                    bridge(port, "providers:probe", bad, status=422)
                assert not calls

                bridge(port, "providers:add", {
                    **source,
                    "apiKey": KEY,
                    "models": [{"id": MODEL, "name": "Echo " + KEY}],
                }, status=422)
                assert bridge(port, "providers:list") == []

                saved = bridge(port, "providers:add", source)
                assert saved["baseUrl"] == url and saved["credentialConfigured"] is False
                # The test oracle requires a key, so it records and refuses the anonymous request.
                assert not bridge(port, "providers:test", source["id"])["ok"]
                assert calls[-1][:2] == ("/chat/v1/models", None)
                assert bridge(port, "providers:credential-replace", {
                    "id": source["id"], "apiKey": KEY,
                })["credentialConfigured"] is True
                assert bridge(port, "providers:test", source["id"])["ok"]

                state_file = Path(bridge(port, "providers:storeInfo")["path"])
                stored = json.loads(state_file.read_bytes())
                assert stored["sources"][0]["requiresCredential"] is True
                assert KEY not in json.dumps(stored)
                assert "credentialConfigured" not in stored["sources"][0]

                # Removing and re-adding the same source ID must discard its old session key.
                assert bridge(port, "providers:delete", source["id"])
                assert not bridge(port, "providers:add", source)["credentialConfigured"]
                assert not bridge(port, "providers:test", source["id"])["ok"]
                assert calls[-1][:2] == ("/chat/v1/models", None)

            with serve(profile, trust) as port:
                assert not bridge(port, "providers:list")[0]["credentialConfigured"]
                assert not bridge(port, "providers:test", source["id"])["ok"]
                assert calls[-1][:2] == ("/chat/v1/models", None)
    print("Hosted source URL validation, credential isolation, and optional keys passed.")


if __name__ == "__main__":
    main()
