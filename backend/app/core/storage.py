import contextlib
import logging
import re
import tempfile
import uuid
from collections.abc import Iterator
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any, BinaryIO

import boto3
from botocore.client import Config as BotoConfig
from botocore.exceptions import ClientError

from app.core.config import settings

logger = logging.getLogger("skillbridge.storage")


class ObjectStorage:
    """S3/MinIO object storage client wrapper."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        public_endpoint_url: str | None = None,
        access_key: str,
        secret_key: str,
        bucket: str,
    ) -> None:
        self.bucket = bucket
        self._lifecycle_configured = False
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=BotoConfig(signature_version="s3v4"),
            region_name="us-east-1",
        )
        effective_public = (public_endpoint_url or "").strip() or endpoint_url
        if effective_public == endpoint_url:
            self._public_client = self._client
        else:
            self._public_client = boto3.client(
                "s3",
                endpoint_url=effective_public,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                config=BotoConfig(signature_version="s3v4"),
                region_name="us-east-1",
            )

    def ensure_staging_lifecycle_rule(
        self,
        *,
        prefix: str | None = None,
        days: int | None = None,
    ) -> None:
        """
        Idempotently configure MinIO/S3 bucket lifecycle rules expiring staged
        evidence chunks and quarantined infected uploads after configured days.
        """
        staging_prefix = prefix if prefix is not None else settings.EVIDENCE_STAGING_PREFIX
        expiry_days = days if days is not None else settings.EVIDENCE_STAGING_LIFECYCLE_DAYS
        staging_rule_id = "expire-evidence-staging"
        quarantine_rule_id = "expire-evidence-quarantine"
        try:
            existing_rules: list[dict[str, Any]] = []
            try:
                current = self._client.get_bucket_lifecycle_configuration(Bucket=self.bucket)
                existing_rules = list(current.get("Rules", []))
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code not in {"NoSuchLifecycleConfiguration", "404", "NotFound"}:
                    raise

            desired_rules: list[dict[str, Any]] = [
                {
                    "ID": staging_rule_id,
                    "Filter": {"Prefix": staging_prefix},
                    "Status": "Enabled",
                    "Expiration": {"Days": expiry_days},
                    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": expiry_days},
                },
                {
                    "ID": quarantine_rule_id,
                    "Filter": {"Prefix": settings.EVIDENCE_QUARANTINE_PREFIX},
                    "Status": "Enabled",
                    "Expiration": {"Days": settings.EVIDENCE_QUARANTINE_RETENTION_DAYS},
                },
            ]
            existing_ids = {
                r.get("ID") for r in existing_rules if r.get("Status") == "Enabled"
            }
            if staging_rule_id in existing_ids and quarantine_rule_id in existing_ids:
                self._lifecycle_configured = True
                return

            managed_ids = {staging_rule_id, quarantine_rule_id}
            updated_rules = [r for r in existing_rules if r.get("ID") not in managed_ids]
            updated_rules.extend(desired_rules)
            self._client.put_bucket_lifecycle_configuration(
                Bucket=self.bucket,
                LifecycleConfiguration={"Rules": updated_rules},
            )
            self._lifecycle_configured = True
        except ClientError as exc:
            logger.warning(
                "Could not apply bucket lifecycle configuration",
                extra={"bucket": self.bucket, "error": str(exc)},
            )

    def ensure_bucket(self) -> None:
        """Create the configured bucket if missing and apply the staging lifecycle rule."""
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self.bucket)
        if not self._lifecycle_configured:
            self.ensure_staging_lifecycle_rule()

    def upload_bytes(
        self,
        *,
        prefix: str,
        extension: str,
        content: bytes,
        content_type: str,
    ) -> str:
        """Upload bytes under a random UUID key and return the storage key."""
        self.ensure_bucket()
        random_key = f"{prefix.strip('/')}/{uuid.uuid4().hex}{extension}"
        self._client.put_object(
            Bucket=self.bucket,
            Key=random_key,
            Body=content,
            ContentType=content_type,
        )
        return random_key

    def upload_stream(
        self,
        *,
        key: str,
        fileobj: BinaryIO | tempfile.SpooledTemporaryFile[bytes],
        size_bytes: int,
        content_type: str,
    ) -> None:
        """Stream bytes from a seekable file object to ``key`` without extra full copies."""
        self.ensure_bucket()
        fileobj.seek(0)
        if size_bytes <= 16 * 1024 * 1024:
            self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=fileobj,
                ContentLength=size_bytes,
                ContentType=content_type,
            )
        else:
            self._client.upload_fileobj(
                Fileobj=fileobj,
                Bucket=self.bucket,
                Key=key,
                ExtraArgs={"ContentType": content_type},
            )

    def object_exists(self, key: str) -> bool:
        """Check whether an object exists in the configured bucket."""
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def head_object_size(self, key: str) -> int | None:
        """Return object ContentLength in bytes or None if absent."""
        try:
            meta = self._client.head_object(Bucket=self.bucket, Key=key)
            return int(meta["ContentLength"])
        except ClientError:
            return None

    def iter_object_chunks(self, key: str, chunk_size: int = 65536) -> Iterator[bytes]:
        """Yield raw byte chunks streamed from an object without buffering the whole object."""
        response = self._client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            for chunk in body.iter_chunks(chunk_size=chunk_size):
                if chunk:
                    yield chunk
        finally:
            body.close()

    def download_bytes(self, key: str) -> bytes:
        """Download object bytes from the configured bucket."""
        response = self._client.get_object(Bucket=self.bucket, Key=key)
        body: bytes = response["Body"].read()
        return body

    def download_to_file(self, key: str, target_path: str) -> int:
        """Stream an object from MinIO to ``target_path`` on disk and return bytes written."""
        written = 0
        with open(target_path, "wb") as out_f:
            for chunk in self.iter_object_chunks(key):
                out_f.write(chunk)
                written += len(chunk)
        return written

    def copy_object(self, *, source_key: str, dest_key: str) -> None:
        """Server-side copy inside the bucket (used for atomic quarantine moves)."""
        self.ensure_bucket()
        self._client.copy_object(
            Bucket=self.bucket,
            CopySource={"Bucket": self.bucket, "Key": source_key},
            Key=dest_key,
        )

    def delete_object(self, key: str) -> None:
        """Delete a single object key (no-op if already missing)."""
        with contextlib.suppress(ClientError):
            self._client.delete_object(Bucket=self.bucket, Key=key)

    def delete_prefix(self, prefix: str) -> int:
        """Delete all objects matching ``prefix``; safe to call repeatedly."""
        self.ensure_bucket()
        deleted = 0
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            contents = page.get("Contents") or []
            if not contents:
                continue
            objects = [{"Key": item["Key"]} for item in contents]
            self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": objects})
            deleted += len(objects)
        return deleted

    def abort_multipart_if_present(self, key: str, upload_id: str | None) -> None:
        """Best-effort abort of an S3 multipart upload if ``upload_id`` is set."""
        if not upload_id:
            return
        with contextlib.suppress(ClientError):
            self._client.abort_multipart_upload(
                Bucket=self.bucket,
                Key=key,
                UploadId=upload_id,
            )

    def generate_presigned_get_url(
        self,
        *,
        key: str,
        mime_type: str,
        original_filename: str,
        expires_in_seconds: int = 180,
        force_attachment: bool = False,
    ) -> str:
        """
        Generate a short-lived S3v4 presigned GET URL using the public endpoint.

        Sets ResponseContentType and ResponseContentDisposition (`inline` for
        PDF/images/video/audio unless ``force_attachment=True``, otherwise `attachment`)
        and sanitizes filename to prevent header injection. Never log the returned URL.
        """
        raw_name = PurePosixPath(original_filename.replace("\\", "/")).name
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name).strip("._") or "document"
        if force_attachment:
            disp_kind = "attachment"
        else:
            is_inline = mime_type == "application/pdf" or mime_type.startswith(
                ("image/", "video/", "audio/")
            )
            disp_kind = "inline" if is_inline else "attachment"
        url: str = self._public_client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentType": mime_type,
                "ResponseContentDisposition": f'{disp_kind}; filename="{safe_name}"',
            },
            ExpiresIn=expires_in_seconds,
        )
        return url


@lru_cache(maxsize=1)
def get_object_storage() -> ObjectStorage:
    """Return cached MinIO/S3 object storage client."""
    return ObjectStorage(
        endpoint_url=settings.MINIO_ENDPOINT,
        public_endpoint_url=settings.MINIO_PUBLIC_ENDPOINT,
        access_key=settings.MINIO_ROOT_USER,
        secret_key=settings.MINIO_ROOT_PASSWORD,
        bucket=settings.MINIO_BUCKET,
    )
