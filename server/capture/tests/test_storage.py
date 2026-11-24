import urllib.error
import urllib.request
from io import StringIO
from unittest import mock

import pytest
from django.core.management import call_command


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
    url = s3.presign_put("up/x.webp", "image/webp", size=10, ttl=60)
    assert http_put(url, b"\x00" * 10, {"Content-Type": "image/webp"}) == 200
    assert s3.object_size("up/x.webp") == 10


@pytest.mark.parametrize("length", [9, 11, 1000])
def test_presigned_put_rejects_other_length(s3, length):
    url = s3.presign_put("up/locked.webp", "image/webp", size=10, ttl=60)
    with pytest.raises(urllib.error.HTTPError) as exc:
        http_put(url, b"\x00" * length, {"Content-Type": "image/webp"})
    assert exc.value.code in (400, 403)
    assert s3.object_size("up/locked.webp") is None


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


def test_delete_keys_raises_on_per_key_errors(s3):
    client = mock.Mock()
    client.delete_objects.return_value = {
        "Errors": [{"Key": "a/1", "Code": "AccessDenied", "Message": "nope"}]
    }
    with mock.patch.object(s3, "internal_client", return_value=client):
        with pytest.raises(s3.StorageError) as exc:
            s3.delete_keys(["a/1", "a/2"])
    assert "a/1" in str(exc.value)
    assert "AccessDenied" in str(exc.value)


def test_delete_keys_ok_without_errors(s3):
    client = mock.Mock()
    client.delete_objects.return_value = {"Deleted": [{"Key": "a/1"}]}
    with mock.patch.object(s3, "internal_client", return_value=client):
        s3.delete_keys(["a/1"])
    client.delete_objects.assert_called_once()


def test_init_storage_command_creates_bucket(s3):
    client = s3.internal_client()
    client.delete_bucket(Bucket=s3.bucket_name())  # the fixture made it; prove the command recreates it
    out = StringIO()
    call_command("argus_init_storage", stdout=out)
    client.head_bucket(Bucket=s3.bucket_name())
    assert s3.bucket_name() in out.getvalue()
