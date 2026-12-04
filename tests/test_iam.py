import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BOTO_TO_IAM = {
    "get_item": "GetItem",
    "put_item": "PutItem",
    "update_item": "UpdateItem",
    "delete_item": "DeleteItem",
    "query": "Query",
    "scan": "Scan",
    "describe_table": "DescribeTable",
    "batch_writer": "BatchWriteItem",
    "batch_write_item": "BatchWriteItem",
    "batch_get_item": "BatchGetItem",
    "transact_write_items": "TransactWriteItems",
}


def test_management_role_allows_every_dynamodb_call():
    source = "".join(p.read_text() for p in (ROOT / "src" / "management").glob("*.py"))
    used = {BOTO_TO_IAM[m] for m in re.findall(r"\.(" + "|".join(BOTO_TO_IAM) + r")\(", source)}

    template = (ROOT / "cloudformation" / "uptime-bootstrap.yaml").read_text()
    data_block = template.split("Sid: Data", 1)[1].split("Resource:", 1)[0]
    allowed = set(re.findall(r"dynamodb:(\w+)", data_block))

    assert used - allowed == set()
