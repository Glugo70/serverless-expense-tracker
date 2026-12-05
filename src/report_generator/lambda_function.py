import csv
import io
import json
import os
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
s3 = boto3.client("s3")
BUCKET = os.environ["BUCKET_NAME"]
DATE_INDEX = "UserDateIndex"


# ---------- helpers ----------

def to_json(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Can't convert {type(value)}")


def respond(status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, default=to_json)}


def get_user_id(event):
    for key, value in (event.get("headers") or {}).items():
        if key.lower() == "x-user-id" and value:
            return value.strip()
    return None


# ---------- periods ----------

def month_range(month):
    """'2026-11' -> (date(2026,11,1), date(2026,11,30))"""
    try:
        year, mon = (int(p) for p in month.split("-"))
        start = date(year, mon, 1)
    except (ValueError, AttributeError):
        raise ValueError("month must be YYYY-MM")
    next_month = date(year + (mon == 12), mon % 12 + 1, 1)
    return start, next_month - timedelta(days=1)


def last_month(today):
    return (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def last_week(today):
    """Monday to Sunday of the week before today."""
    this_monday = today - timedelta(days=today.weekday())
    start = this_monday - timedelta(days=7)
    return start, start + timedelta(days=6)


# ---------- data ----------

def expenses_between(user_id, start, end):
    kwargs = {"IndexName": DATE_INDEX,
              "KeyConditionExpression": Key("userId").eq(user_id)
              & Key("date").between(start.isoformat(), end.isoformat())}
    items = []
    while True:
        page = table.query(**kwargs)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def users_active_between(start, end):
    """Every user who logged at least one expense in the period."""
    kwargs = {"ProjectionExpression": "userId",
              "FilterExpression": Attr("date").between(start.isoformat(), end.isoformat())}
    users = set()
    while True:
        page = table.scan(**kwargs)
        users.update(i["userId"] for i in page["Items"])
        if "LastEvaluatedKey" not in page:
            return sorted(users)
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# ---------- the report ----------

def build_report(user_id, report_type, start, end):
    items = expenses_between(user_id, start, end)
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
    summary = {
        "userId": user_id, "reportType": report_type,
        "periodStart": start.isoformat(), "periodEnd": end.isoformat(),
        "totalSpent": total, "expenseCount": len(items), "byCategory": by_category,
        "largestExpense": max(items, key=lambda i: i["amount"], default=None),
    }

    # CSV version: summary on top, every expense underneath
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["category", "total", "count", "percent"])
    for c in by_category:
        w.writerow([c["category"], c["total"], c["count"], c["percent"]])
    w.writerow(["TOTAL", total, len(items), 100 if items else 0])
    w.writerow([])
    w.writerow(["date", "category", "amount", "description"])
    for i in sorted(items, key=lambda x: x["date"]):
        w.writerow([i["date"], i["category"], i["amount"], i.get("description", "")])

    # Save both files to S3
    label = start.strftime("%Y-%m") if report_type == "monthly" else f"{start}_to_{end}"
    base = f"reports/{user_id}/{report_type}/{label}"
    s3.put_object(Bucket=BUCKET, Key=base + ".json", ContentType="application/json",
                  Body=json.dumps(summary, default=to_json, indent=2))
    s3.put_object(Bucket=BUCKET, Key=base + ".csv", ContentType="text/csv",
                  Body=buf.getvalue())
    print(f"Saved {base}.json and .csv ({len(items)} expenses)")
    return summary, base


def download_link(key):
    """Temporary (1 hour) link to a private S3 file."""
    return s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": key},
                                     ExpiresIn=3600)


# ---------- entry points ----------

def scheduled_run(report_type):
    """Called by EventBridge: report on last week/month for every active user."""
    today = date.today()
    if report_type == "weekly":
        start, end = last_week(today)
    else:
        start, end = month_range(last_month(today))
    users = users_active_between(start, end)
    for user in users:
        build_report(user, report_type, start, end)
    return {"reportType": report_type, "periodStart": start.isoformat(),
            "periodEnd": end.isoformat(), "usersProcessed": len(users)}


def api_request(event):
    """Called through API Gateway: POST /reports builds one, GET /reports lists them."""
    user_id = get_user_id(event)
    if not user_id:
        return respond(401, {"error": "Missing X-User-Id header"})
    try:
        if event["httpMethod"] == "POST":
            body = json.loads(event.get("body") or "{}")
            start, end = month_range(body.get("month") or last_month(date.today()))
            summary, base = build_report(user_id, "monthly", start, end)
            return respond(201, {"summary": summary,
                                 "jsonUrl": download_link(base + ".json"),
                                 "csvUrl": download_link(base + ".csv")})
        if event["httpMethod"] == "GET":
            page = s3.list_objects_v2(Bucket=BUCKET, Prefix=f"reports/{user_id}/")
            reports = [{"key": o["Key"], "downloadUrl": download_link(o["Key"])}
                       for o in page.get("Contents", [])]
            return respond(200, {"count": len(reports), "reports": reports})
        return respond(405, {"error": "Method not allowed"})
    except (ValueError, json.JSONDecodeError) as err:
        return respond(400, {"error": str(err)})
    except Exception as err:
        print(f"ERROR: {err!r}")
        return respond(500, {"error": "Internal server error"})


def lambda_handler(event, context):
    if "httpMethod" in event:          # came from API Gateway
        return api_request(event)

    # came from an EventBridge schedule: use reportType if given,
    # otherwise tell weekly/monthly apart by the rule's name
    report_type = event.get("reportType")
    if not report_type:
        rule_arns = " ".join(event.get("resources", []))
        report_type = "weekly" if "weekly" in rule_arns else "monthly"
    print(f"Scheduled run: {report_type}")
    return scheduled_run(report_type)