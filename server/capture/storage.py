"""Thin wrapper over the S3 API. All object-storage access in Argus goes through here."""
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError
from django.conf import settings

_BOTO_CONFIG = Config(
    signature_version="s3v4",
    s3={"addressing_style": "path"},
    # Newer boto3 adds CRC checksums by default; S3-compatible servers and presigned PUTs dislike that.
    request_checksum_calculation="when_required",
    response_checksum_validation="when_required",
    retries={"max_attempts": 3, "mode": "standard"},
)


class StorageError(Exception):
    """The S3 API accepted a request but reported per-object failures."""


def _client(endpoint_url):
    cfg = settings.ARGUS_S3
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        region_name=cfg["region"],
        config=_BOTO_CONFIG,
    )


def internal_client():
    return _client(settings.ARGUS_S3["endpoint_url"])


def public_client():
    return _client(settings.ARGUS_S3["public_endpoint_url"])


def bucket_name():
    return settings.ARGUS_S3["bucket"]


def ensure_bucket(wait_seconds=30):
    """Create the bucket if missing. Retries while the S3 service is still starting."""
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            client = internal_client()
            try:
                client.head_bucket(Bucket=bucket_name())
            except ClientError:
                client.create_bucket(Bucket=bucket_name())
            return
        except (EndpointConnectionError, ClientError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def presign_put(key, content_type, size, ttl):
    """Presigned PUT that only accepts exactly `size` bytes (Content-Length is a signed header)."""
    return public_client().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name(), "Key": key, "ContentType": content_type, "ContentLength": size},
        ExpiresIn=ttl,
        HttpMethod="PUT",
    )


def presign_get(key, ttl=300):
    return public_client().generate_presigned_url(
        "get_object", Params={"Bucket": bucket_name(), "Key": key}, ExpiresIn=ttl
    )


def object_size(key):
    """Size in bytes, or None if the object does not exist."""
    try:
        return internal_client().head_object(Bucket=bucket_name(), Key=key)["ContentLength"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def put_bytes(key, data, content_type):
    internal_client().put_object(Bucket=bucket_name(), Key=key, Body=data, ContentType=content_type)


def download_to(key, path):
    internal_client().download_file(bucket_name(), key, path)


def delete_keys(keys):
    keys = list(keys)
    client = internal_client()
    for i in range(0, len(keys), 1000):
        chunk = keys[i : i + 1000]
        response = client.delete_objects(
            Bucket=bucket_name(), Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True}
        )
        errors = response.get("Errors") or []
        if errors:
            detail = ", ".join(f"{e.get('Key')}: {e.get('Code')} {e.get('Message', '')}".strip() for e in errors)
            raise StorageError(f"Failed to delete {len(errors)} object(s): {detail}")
