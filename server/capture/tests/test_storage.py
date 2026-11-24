import urllib.request


def http_put(url, data, headers):
    req = urllib.request.Request(url, data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def test_put_and_size(s3):
    s3.put_bytes("a/b.txt", b"hello", "text/plain")
    assert s3.object_size("a/b.txt") == 5


def test_missing_object_size_is_none(s3):
    assert s3.object_size("nope/missing.bin") is None


def test_presigned_put_upload(s3):
    url = s3.presign_put("up/x.webp", "image/webp", ttl=60)
    assert http_put(url, b"\x00" * 10, {"Content-Type": "image/webp"}) == 200
    assert s3.object_size("up/x.webp") == 10


def test_presigned_get(s3):
    s3.put_bytes("g/y.txt", b"data", "text/plain")
    with urllib.request.urlopen(s3.presign_get("g/y.txt", ttl=60), timeout=10) as resp:
        assert resp.read() == b"data"


def test_delete_keys(s3):
    for i in range(3):
        s3.put_bytes(f"d/{i}", b"x", "application/octet-stream")
    s3.delete_keys(["d/0", "d/1", "d/2"])
    assert all(s3.object_size(f"d/{i}") is None for i in range(3))


def test_delete_keys_empty_is_noop(s3):
    s3.delete_keys([])


def test_download_to(s3, tmp_path):
    s3.put_bytes("dl/z.bin", b"abc", "application/octet-stream")
    target = tmp_path / "z.bin"
    s3.download_to("dl/z.bin", str(target))
    assert target.read_bytes() == b"abc"
