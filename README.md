\# Serverless Expense Tracker



\*\*IT 461 Final Project - Giovanni Lugo\*\*



A serverless backend for logging purchases and getting spending reports by category. There is no website: you use it through a REST API with curl or Postman. Every request includes an `X-User-Id` header that says which user it belongs to.



\## What it does

\- Log expenses (amount, category, description, date)

\- List, view, edit and delete expenses, filtered by month and/or category

\- Live monthly summary: totals and percentages by category

\- Generate a report saved to S3 as JSON + CSV, with a temporary download link

\- Automatic weekly (Mondays) and monthly (1st of the month) reports for every active user



\## Architecture



```mermaid

flowchart LR

&#x20;   C\[curl / Postman] --> AG\[API Gateway<br/>REST API]

&#x20;   AG -->|/expenses, /summary| L1\[Lambda: ExpensesApi]

&#x20;   AG -->|/reports| L2\[Lambda: ReportGenerator]

&#x20;   EB\[EventBridge<br/>weekly + monthly] --> L2

&#x20;   L1 <--> DB\[(DynamoDB<br/>Expenses)]

&#x20;   L2 --> DB

&#x20;   L2 --> S3\[(S3<br/>reports bucket)]

&#x20;   L1 -.-> CW\[CloudWatch Logs]

&#x20;   L2 -.-> CW

```



| Service | Its job in this project |

|---|---|

| \*\*API Gateway\*\* | Public REST endpoint. Sends `/expenses` and `/summary` to ExpensesApi and `/reports` to ReportGenerator (Lambda proxy integration). |

| \*\*Lambda: ExpensesApi\*\* | Python. Checks the `X-User-Id` header, validates input, and creates/reads/updates/deletes expenses. Computes the monthly summary. |

| \*\*Lambda: ReportGenerator\*\* | Python. Builds a report (totals by category, largest expense) and saves it to S3 as JSON and CSV. Runs from the API or on a schedule. |

| \*\*DynamoDB\*\* | `Expenses` table. Partition key `userId`, sort key `expenseId`, so each user only touches their own items. Global secondary index `UserDateIndex` (`userId` + `date`) finds one user's expenses for a date range in a single query. |

| \*\*S3\*\* | Private bucket `expense-reports-glugo70` holding reports at `reports/{userId}/{weekly or monthly}/{period}.json/.csv`. Downloads use presigned URLs that expire after 1 hour. |

| \*\*EventBridge\*\* | Two schedule rules: `weekly-expense-report` (Mondays 06:00 UTC) and `monthly-expense-report` (1st of the month 06:00 UTC). |

| \*\*CloudWatch Logs\*\* | Every request and error is logged for debugging. |



\## Data flow



\*\*Logging an expense\*\*

1\. Client sends `POST /expenses` with a JSON body and the `X-User-Id` header.

2\. API Gateway passes the full request to ExpensesApi.

3\. The Lambda validates the input, creates a unique ID, and saves the item to DynamoDB.

4\. It returns `201 Created` with the saved expense.



\*\*Monthly report (scheduled)\*\*

1\. On the 1st, EventBridge invokes ReportGenerator.

2\. The Lambda finds every user with expenses last month.

3\. For each user it queries `UserDateIndex`, totals spending by category, and writes JSON + CSV files to S3.

4\. Users list and download their reports with `GET /reports`.



\## API



Base URL: `https://<api-id>.execute-api.us-east-1.amazonaws.com/dev`. Every request needs `-H "X-User-Id: <name>"`.



| Method | Path | Body / query | Result |

|---|---|---|---|

| POST | `/expenses` | `{"amount": 12.50, "category": "food", "description": "lunch", "date": "2026-12-04"}` | 201 + expense |

| GET | `/expenses` | `?month=2026-12\&category=food` (optional) | 200 list, newest first |

| GET | `/expenses/{expenseId}` | | 200 or 404 |

| PUT | `/expenses/{expenseId}` | any of amount, category, description, date | 200 + updated expense |

| DELETE | `/expenses/{expenseId}` | | 200 or 404 |

| GET | `/summary` | `?month=2026-12` | 200 totals by category |

| POST | `/reports` | `{"month": "2026-12"}` | 201 summary + download links |

| GET | `/reports` | | 200 list of saved reports |



Errors: `400` bad input, `401` missing `X-User-Id`, `404` not found, `500` server error.



\### Example

```bash

API=https://<api-id>.execute-api.us-east-1.amazonaws.com/dev

curl -X POST $API/expenses -H "X-User-Id: giovanni" -H "Content-Type: application/json" \\

&#x20; -d '{"amount": 38.00, "category": "gas", "description": "Fill up", "date": "2026-12-03"}'

curl "$API/summary?month=2026-12" -H "X-User-Id: giovanni"

```



\## Setup (AWS Academy Learner Lab)

Built in the AWS Console. Both Lambdas use the existing \*\*LabRole\*\*, since Learner Lab can't create IAM roles. Full settings are in \[docs/setup-notes.md](docs/setup-notes.md).



\## Repository layout

```

src/expenses\_api/lambda\_function.py      ExpensesApi Lambda

src/report\_generator/lambda\_function.py  ReportGenerator Lambda

docs/setup-notes.md                      AWS resource settings

```



\## References

\- Inspiration: mowamed, \*Serverless-Expense-Manager\*: https://github.com/mowamed/Serverless-Expense-Manager

\- AWS: Using Lambda with API Gateway: https://docs.aws.amazon.com/lambda/latest/dg/services-apigateway-tutorial.html

\- AWS: DynamoDB global secondary indexes: https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/GSI.html

\- AWS: Lambda with scheduled EventBridge rules: https://docs.aws.amazon.com/lambda/latest/dg/with-eventbridge-scheduler.html

\- AWS: S3 presigned URLs: https://docs.aws.amazon.com/AmazonS3/latest/userguide/ShareObjectPreSignedURL.html

\- \*\*AI tools:\*\* Claude (Anthropic) was used as a step-by-step guide for building the project in the AWS Console and helped write the Lambda code and this README.

