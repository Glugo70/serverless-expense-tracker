# AWS setup notes

## DynamoDB
- Table: Expenses (on-demand)
- Partition key: userId (String)
- Sort key: expenseId (String)
- GSI: UserDateIndex - userId (String) + date (String), projection ALL

## S3
- Bucket: expense-reports-glugo70 (private, block all public access)

## API Gateway
- REST API: ExpenseTrackerApi, stage dev
- URL: https://ny05xn59ve.execute-api.us-east-1.amazonaws.com/dev
- POST /expenses -> ExpensesApi (Lambda proxy)
- GET /expenses, GET/PUT/DELETE /expenses/{expenseId}, GET /summary -> ExpensesApi
- GET /expenses, GET/PUT/DELETE /expenses/{expenseId}, GET /summary -> ExpensesApi

## ReportGenerator Lambda
- Env: TABLE_NAME=Expenses, BUCKET_NAME=expense-reports-glugo70, timeout 1 min
- Saves reports/{userId}/{weekly|monthly}/{period}.json + .csv to S3
- GET/POST /reports -> ReportGenerator

## EventBridge
- weekly-expense-report: cron(0 6 ? * MON *) -> ReportGenerator
- monthly-expense-report: cron(0 6 1 * ? *) -> ReportGenerator
