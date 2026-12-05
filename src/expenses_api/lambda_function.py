import json
import os
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
DATE_INDEX = "UserDateIndex"


# ---------- helpers ----------

def to_json(value):
    """DynamoDB gives numbers back as Decimal; turn them into normal numbers."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Can't convert {type(value)}")


def respond(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=to_json),
    }


def get_user_id(event):
    headers = event.get("headers") or {}
    for key, value in headers.items():
        if key.lower() == "x-user-id" and value:
            return value.strip()
    return None


def read_body(event):
    try:
        return json.loads(event.get("body") or "{}", parse_float=Decimal)
    except json.JSONDecodeError:
        raise ValueError("Body must be valid JSON")


def month_range(month):
    """'2026-11' -> ('2026-11-01', '2026-11-30')"""
    try:
        year, mon = (int(p) for p in month.split("-"))
        start = date(year, mon, 1)
    except (ValueError, AttributeError):
        raise ValueError("month must be YYYY-MM")
    next_month = date(year + (mon == 12), mon % 12 + 1, 1)
    return start.isoformat(), (next_month - timedelta(days=1)).isoformat()


# ---------- validation ----------

def clean_amount(value):
    try:
        amount = Decimal(str(value).replace("$", "").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ValueError("amount must be a number")
    if not amount.is_finite() or amount <= 0:
        raise ValueError("amount must be greater than 0")
    return amount.quantize(Decimal("0.01"))


def clean_category(value):
    category = (value or "").strip().lower() if isinstance(value, str) else ""
    if not category:
        raise ValueError("category is required")
    return category


def clean_date(value):
    if not value:
        return date.today().isoformat()
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD")


def clean_description(value):
    return str(value or "").strip()[:200]


# ---------- routes ----------

def create_expense(user_id, event):
    body = read_body(event)
    now = datetime.now(timezone.utc).isoformat()
    item = {
        "userId": user_id,
        "expenseId": str(uuid.uuid4()),
        "amount": clean_amount(body.get("amount")),
        "category": clean_category(body.get("category")),
        "description": clean_description(body.get("description")),
        "date": clean_date(body.get("date")),
        "createdAt": now,
        "updatedAt": now,
    }
    table.put_item(Item=item)
    print(f"Created expense {item['expenseId']} for {user_id}")
    return respond(201, item)


def query_by_date(user_id, start=None, end=None, category=None):
    """Get a user's expenses (newest first) using the UserDateIndex."""
    key = Key("userId").eq(user_id)
    if start and end:
        key = key & Key("date").between(start, end)
    kwargs = {"IndexName": DATE_INDEX, "KeyConditionExpression": key, "ScanIndexForward": False}
    if category:
        kwargs["FilterExpression"] = Attr("category").eq(category)

    items = []
    while True:
        page = table.query(**kwargs)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def list_expenses(user_id, event):
    params = event.get("queryStringParameters") or {}
    start = end = None
    if params.get("month"):
        start, end = month_range(params["month"])
    category = clean_category(params["category"]) if params.get("category") else None
    items = query_by_date(user_id, start, end, category)
    return respond(200, {"count": len(items), "expenses": items})


def get_expense(user_id, expense_id):
    item = table.get_item(Key={"userId": user_id, "expenseId": expense_id}).get("Item")
    if not item:
        return respond(404, {"error": "Expense not found"})
    return respond(200, item)


def update_expense(user_id, expense_id, event):
    body = read_body(event)
    cleaners = {"amount": clean_amount, "category": clean_category,
                "description": clean_description, "date": clean_date}
    changes = {field: clean(body[field]) for field, clean in cleaners.items() if field in body}
    if not changes:
        raise ValueError("Send at least one of: amount, category, description, date")
    changes["updatedAt"] = datetime.now(timezone.utc).isoformat()

    try:
        result = table.update_item(
            Key={"userId": user_id, "expenseId": expense_id},
            UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in changes),
            ExpressionAttributeNames={f"#{k}": k for k in changes},
            ExpressionAttributeValues={f":{k}": v for k, v in changes.items()},
            ConditionExpression="attribute_exists(expenseId)",  # don't create new items
            ReturnValues="ALL_NEW",
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return respond(404, {"error": "Expense not found"})
        raise
    return respond(200, result["Attributes"])


def delete_expense(user_id, expense_id):
    try:
        table.delete_item(
            Key={"userId": user_id, "expenseId": expense_id},
            ConditionExpression="attribute_exists(expenseId)",
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return respond(404, {"error": "Expense not found"})
        raise
    print(f"Deleted expense {expense_id} for {user_id}")
    return respond(200, {"deleted": expense_id})


def monthly_summary(user_id, event):
    params = event.get("queryStringParameters") or {}
    month = params.get("month") or date.today().strftime("%Y-%m")
    start, end = month_range(month)
    items = query_by_date(user_id, start, end)

    total = sum((i["amount"] for i in items), Decimal("0"))
    totals = defaultdict(lambda: {"total": Decimal("0"), "count": 0})
    for i in items:
        totals[i["category"]]["total"] += i["amount"]
        totals[i["category"]]["count"] += 1

    by_category = [
        {"category": cat, "total": t["total"], "count": t["count"],
         "percent": round(float(t["total"] / total * 100), 1) if total else 0}
        for cat, t in sorted(totals.items(), key=lambda kv: kv[1]["total"], reverse=True)
    ]
    return respond(200, {"month": month, "totalSpent": total,
                         "expenseCount": len(items), "byCategory": by_category})


# ---------- router ----------

def lambda_handler(event, context):
    user_id = get_user_id(event)
    if not user_id:
        return respond(401, {"error": "Missing X-User-Id header"})

    method = event.get("httpMethod")
    resource = event.get("resource")
    expense_id = (event.get("pathParameters") or {}).get("expenseId")
    print(f"{method} {resource} user={user_id}")

    try:
        if resource == "/expenses" and method == "POST":
            return create_expense(user_id, event)
        if resource == "/expenses" and method == "GET":
            return list_expenses(user_id, event)
        if resource == "/expenses/{expenseId}" and method == "GET":
            return get_expense(user_id, expense_id)
        if resource == "/expenses/{expenseId}" and method == "PUT":
            return update_expense(user_id, expense_id, event)
        if resource == "/expenses/{expenseId}" and method == "DELETE":
            return delete_expense(user_id, expense_id)
        if resource == "/summary" and method == "GET":
            return monthly_summary(user_id, event)
        return respond(404, {"error": f"No route for {method} {resource}"})
    except ValueError as err:
        return respond(400, {"error": str(err)})
    except Exception as err:
        print(f"ERROR: {err!r}")
        return respond(500, {"error": "Internal server error"})