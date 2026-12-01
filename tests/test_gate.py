from evals.codehash import code_hash


def test_code_hash_ignores_line_endings(tmp_path):
    (tmp_path / "a.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    h_crlf = code_hash(tmp_path)
    (tmp_path / "a.py").write_bytes(b"x = 1\ny = 2\n")
    assert code_hash(tmp_path) == h_crlf


def test_code_hash_changes_with_code(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    h1 = code_hash(tmp_path)
    (tmp_path / "a.py").write_text("x = 2\n")
    assert code_hash(tmp_path) != h1


def test_code_hash_skips_pycache(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    h1 = code_hash(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "b.py").write_text("junk\n")
    assert code_hash(tmp_path) == h1
