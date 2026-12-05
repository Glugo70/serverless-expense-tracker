# AWS setup notes

## DynamoDB
- Table: Expenses (on-demand)
- Partition key: userId (String)
- Sort key: expenseId (String)
- GSI: UserDateIndex - userId (String) + date (String), projection ALL

## S3
- Bucket: expense-reports-glugo70 (private, block all public access)
