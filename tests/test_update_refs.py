from n1.update import parse_refs

SHA = "d1d7c42de220ef2adf67c6f35ecfc088375e1baa"


def test_parse_refs_lightweight_tag():
    body = f"001e# service=git-upload-pack\n0000015a{'a' * 40} HEAD\0multi_ack\n003f{SHA} refs/tags/stable\n0000".encode()
    assert parse_refs(body) == SHA


def test_parse_refs_prefers_peeled_annotated_tag():
    body = f"003f{'b' * 40} refs/tags/stable\n0042{SHA} refs/tags/stable^{{}}\n".encode()
    assert parse_refs(body) == SHA


def test_parse_refs_missing_tag():
    assert parse_refs(b"003f" + b"c" * 40 + b" refs/heads/main\n") is None
