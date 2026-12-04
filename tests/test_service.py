from pathlib import Path

from n1 import service


def test_units_have_keepalive():
    p = service.render_plist("/v/bin/python", Path("/h/.n1"), "/v/bin:/usr/bin")
    assert "<key>KeepAlive</key><true/>" in p and "/v/bin/python" in p
    import plistlib
    plistlib.loads(p.encode())
    u = service.render_unit("/v/bin/python", Path("/h/.n1"), "/v/bin")
    assert "Restart=always" in u and "ExecStart=/v/bin/python -m n1 run" in u
