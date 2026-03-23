import json

import boto3

from concord_orchestrator.core.config import Settings


class AuditService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        client_kwargs = {"region_name": settings.aws_region}
        if settings.aws_endpoint_url:
            client_kwargs["endpoint_url"] = settings.aws_endpoint_url
            client_kwargs["aws_access_key_id"] = "test"
            client_kwargs["aws_secret_access_key"] = "test"
        self.s3_client = boto3.client("s3", **client_kwargs)

    def upload_json(self, *, key: str, payload: dict) -> str:
        body = json.dumps(payload).encode("utf-8")
        self.s3_client.put_object(
            Bucket=self.settings.audit_bucket_name,
            Key=key,
            Body=body,
            ContentType="application/json",
        )
        return f"s3://{self.settings.audit_bucket_name}/{key}"
