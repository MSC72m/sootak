from botocore.exceptions import ClientError

from sootak.common.errors import InternalError

from sootak.platform.storage.s3 import S3Storage


def _bucket_not_found(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code in {"404", "NoSuchBucket", "NotFound"}


async def ensure_bucket_exists(*, storage: S3Storage) -> None:
    settings = storage._settings
    try:
        async with storage._client_cm() as client:
            try:
                await client.head_bucket(Bucket=settings.s3_bucket_name)
            except ClientError as exc:
                if not _bucket_not_found(exc):
                    raise
                await client.create_bucket(Bucket=settings.s3_bucket_name)
    except ClientError as exc:
        raise InternalError("failed to ensure storage bucket exists") from exc
