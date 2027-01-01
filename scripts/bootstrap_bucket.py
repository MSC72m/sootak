from __future__ import annotations

import argparse
import asyncio
from typing import Any, cast

import aioboto3
from botocore.exceptions import ClientError

from sootak.common.config import get_settings


def _bucket_not_found(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code in {"404", "NoSuchBucket", "NotFound"}


def _is_access_denied(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code in {"403", "AccessDenied", "AllAccessDisabled"}


async def _delete_bucket_contents(client: Any, bucket: str) -> None:
    paginator = client.get_paginator("list_object_versions")
    async for page in paginator.paginate(Bucket=bucket):
        objects = []
        for item in page.get("Versions", []):
            objects.append({"Key": item["Key"], "VersionId": item["VersionId"]})
        for item in page.get("DeleteMarkers", []):
            objects.append({"Key": item["Key"], "VersionId": item["VersionId"]})
        if objects:
            await client.delete_objects(Bucket=bucket, Delete={"Objects": objects, "Quiet": True})

    paginator = client.get_paginator("list_objects_v2")
    async for page in paginator.paginate(Bucket=bucket):
        objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
        if objects:
            await client.delete_objects(Bucket=bucket, Delete={"Objects": objects, "Quiet": True})


async def _ensure_bucket_security(client: Any, bucket: str) -> None:
    try:
        await client.put_public_access_block(
            Bucket=bucket,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
    except ClientError as exc:
        if _is_access_denied(exc):
            raise RuntimeError(
                "Missing permission for PutPublicAccessBlock on bucket "
                f"{bucket!r}. Grant write/admin bucket permissions for this access key."
            ) from exc
        raise
    try:
        await client.put_bucket_acl(Bucket=bucket, ACL="private")
    except ClientError as exc:
        if _is_access_denied(exc):
            raise RuntimeError(
                "Missing permission for PutBucketAcl on bucket "
                f"{bucket!r}. Grant ACL update permission for this access key."
            ) from exc
        # Some S3-compatible providers disable ACL APIs.
        pass


async def _create_bucket_if_missing(client: Any, bucket: str) -> bool:
    try:
        await client.head_bucket(Bucket=bucket)
        print(f"Bucket exists: {bucket}")
        return False
    except ClientError as exc:
        if _is_access_denied(exc):
            raise RuntimeError(
                f"Access denied for bucket {bucket!r}. Check S3 credentials/policy before bootstrap."
            ) from exc
        if not _bucket_not_found(exc):
            raise

    await client.create_bucket(Bucket=bucket)
    print(f"Bucket created: {bucket}")
    return True


async def main(recreate: bool) -> None:
    settings = get_settings()
    target_bucket = settings.s3_bucket_name

    session = aioboto3.Session()
    async with cast(Any, session.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key_id,
        aws_secret_access_key=settings.s3_secret_access_key,
    )) as client:
        if settings.s3_bucket_name != target_bucket:
            print(
                "Warning: S3_BUCKET_NAME is set to "
                f"{settings.s3_bucket_name!r}; creating {target_bucket!r} as requested."
            )

        created = await _create_bucket_if_missing(client, target_bucket)

        if recreate and not created:
            print(f"Recreate requested for bucket: {target_bucket}")
            await _delete_bucket_contents(client, target_bucket)
            await client.delete_bucket(Bucket=target_bucket)
            print(f"Bucket deleted: {target_bucket}")
            await client.create_bucket(Bucket=target_bucket)
            print(f"Bucket recreated: {target_bucket}")

        await _ensure_bucket_security(client, target_bucket)
        print(f"Bucket security configured: {target_bucket}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bootstrap secure S3 bucket for Sootak")
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Delete and recreate configured S3 bucket (destructive)",
    )
    args = parser.parse_args()
    asyncio.run(main(recreate=args.recreate))
