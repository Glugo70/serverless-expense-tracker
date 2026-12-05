import json
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import boto3

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def respond(status, body):
    """Build the response API Gateway expects."""
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def get_user_id(event):
    """Read the X-User-Id header (header names can arrive in any case)."""
    headers = event.get("headers") or {}
    for key, value in headers.items():
        if key.lower() == "x-user-id" and value:
            return value.strip()
    return None


def create_expense(user_id, event):
    body = json.loads(event.get("body") or "{}", parse_float=Decimal)

    # --- validate ---
    try:
        amount = Decimal(str(body.get("amount")))
    except Exception:
        return respond(400, {"error": "amount must be a number"})
    if amount <= 0:
        return respond(400, {"error": "amount must be greater than 0"})

    category = (body.get("category") or "").strip().lower()
    if not category:
        return respond(400, {"error": "category is required"})

    expense_date = body.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(expense_date)
    except ValueError:
        return respond(400, {"error": "date must be YYYY-MM-DD"})

    # --- save ---
    item = {
        "userId": user_id,
        "expenseId": str(uuid.uuid4()),
        "amount": amount,
        "category": category,
        "description": (body.get("description") or "").strip(),
        "date": expense_date,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    table.put_item(Item=item)
    print(f"Created expense {item['expenseId']} for {user_id}")  # shows up in CloudWatch
    return respond(201, item)


def lambda_handler(event, context):
    user_id = get_user_id(event)
    if not user_id:
        return respond(401, {"error": "Missing X-User-Id header"})

    method = event.get("httpMethod")
    resource = event.get("resource")

    if resource == "/expenses" and method == "POST":
        return create_expense(user_id, event)

    return respond(404, {"error": f"No route for {method} {resource}"})