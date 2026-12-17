"""Line-oriented desktop adapter. Only the installed SDK talks to the service."""
import json
from pathlib import Path
import sys

source = Path(__file__).resolve().parents[1] / "src"
if (source / "maapetit/radar_client.py").is_file():
    sys.path.insert(0, str(source))

from maapetit import radar_client as radar


class Session:
    def __init__(self):
        self.channel = None
        self.api = None

    def close(self):
        if self.channel is not None:
            self.channel.close()
            self.channel = None

    def request(self, action):
        if action != "status" and action not in radar.SECTIONS:
            return {"error": "section"}
        try:
            if self.api is None or action == "status":
                self.api = radar.sdk()
            elif self.api.release != radar.current().name:
                raise radar.Unavailable("changed")
            client = self.api.client
            reused = self.channel is not None
            if not reused:
                self.channel = client.connect()
            if action == "status":
                try:
                    info = client.hello(self.channel)
                except (OSError, EOFError):
                    # A restarted broker invalidates idle pipes. Retry only the handshake.
                    if not reused:
                        raise
                    self.close()
                    self.channel = client.connect()
                    info = client.hello(self.channel)
                return dict(ready=True, version=info["version"], protocol=info["protocol"],
                            capabilities=info["capabilities"])
            return client.rpc(self.channel, op="query", section=action)
        except radar.Unavailable as exc:
            self.close()
            return dict(ready=False, reason=str(exc), error="unavailable")
        except (OSError, ValueError, KeyError, RuntimeError, EOFError):
            self.close()
            return dict(ready=False, reason="disconnected", error="unavailable")


if __name__ == "__main__":
    session = Session()
    try:
        if sys.argv[1:] == ["status"]:
            print(json.dumps(session.request("status")))
        else:
            for line in sys.stdin:
                print(json.dumps(session.request(line.strip()), allow_nan=False), flush=True)
    finally:
        session.close()
