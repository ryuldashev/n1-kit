from n1.daemon import acquire_lock


def test_single_instance_lock(tmp_path):
    a = acquire_lock(tmp_path / "d.lock")
    assert a is not None
    assert acquire_lock(tmp_path / "d.lock") is None  # second holder refused
    a.close()
    b = acquire_lock(tmp_path / "d.lock")
    assert b is not None
    b.close()
