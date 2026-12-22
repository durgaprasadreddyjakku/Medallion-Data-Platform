# Automated Medallion-Pattern Data Ingestion & Lineage Verification Pipeline

A serverless AWS ETL starter project for CSV and JSON operational exports.

## What is included

- **Bronze:** preserve original uploaded objects in S3 with ingestion metadata.
- **Silver:** validate schemas and types, enforce missing-value thresholds, normalize records, deduplicate, and separate rejected records.
- **Gold:** generate business KPIs and a colorful, responsive HTML report.
- **Lineage:** record source, execution ID, record counts, output locations, status, and errors.
- **Orchestration:** AWS Step Functions definition with success and failure lineage paths.
- **Automation:** EventBridge rule template for new S3 object events in `incoming/`.
- **Tests:** local unit tests for parsing, validation, deduplication, and KPI calculations.

The project uses Python's standard library plus `boto3` in AWS Lambda. It writes curated CSV and JSON files so there is no native dependency or Lambda layer to package. Parquet can be added later with AWS Glue or a packaged `pyarrow` runtime.

## Project layout

```text
medallion_pipeline_aws/
├── src/
│   ├── common.py
│   ├── bronze.py
│   ├── silver.py
│   ├── gold.py
│   └── lineage.py
├── statemachine/
│   └── medallion_workflow.asl.json
├── events/
│   ├── bronze_test_event.json
│   └── s3_object_created_event.json
├── sample_data/
│   ├── sales.csv
│   └── customers.json
├── policies/
│   └── README.md
├── tests/
│   └── test_pipeline.py
├── template.yaml
├── requirements.txt
└── README.md
```

## Data contract

### Sales CSV
Required columns: `transaction_id`, `customer`, `amount`, `date`.

- `transaction_id`: non-empty string.
- `customer`: non-empty string.
- `amount`: numeric and greater than or equal to zero.
- `date`: ISO date in `YYYY-MM-DD`.
- Duplicate rows are removed by `transaction_id`.
- Missing or invalid required values are rejected, not silently guessed.

### Customers JSON
Expected input is a JSON array of objects with:
`customer_id`, `customer`, `city`.

- `customer_id`: non-empty string or number.
- `customer`: non-empty string.
- `city`: optional; missing values become `Unknown`.
- Duplicate rows are removed by `customer_id`.

The default missing-value threshold is 20% for required fields. A file exceeding this threshold fails validation. Rows with invalid values are written to `rejected/`.

## S3 key layout

```text
incoming/<source-file>
bronze/year=YYYY/month=MM/day=DD/<source-file>
silver/<dataset>/year=YYYY/month=MM/day=DD/<source-file>.csv
rejected/<dataset>/year=YYYY/month=MM/day=DD/<source-file>.rejected.json
gold/year=YYYY/month=MM/day=DD/kpi_summary.json
gold/year=YYYY/month=MM/day=DD/dashboard.html
lineage/year=YYYY/month=MM/day=DD/<execution-id>.json
```

All dates are UTC ingestion dates. Business metrics group sales by the transaction's business date.

## Deploy later with AWS SAM

You said the AWS services will be connected later. The source code and infrastructure template are included, but nothing has been deployed or connected by creating this folder.

Prerequisites when you are ready:
- AWS account and configured AWS CLI credentials.
- AWS SAM CLI.
- An S3 bucket name that is globally unique.
- An AWS region.

1. Review `template.yaml`, especially the bucket name parameter and IAM policies.
2. Build and deploy:

```bash
sam build
sam deploy --guided
```

3. When prompted, provide a unique `BucketName` and choose your region.
4. The template creates the S3 bucket, four Lambda functions, Step Functions state machine, EventBridge rule, and required execution roles.
5. Upload files to the created bucket's `incoming/` prefix to trigger the workflow.

**Important:** AWS resources can incur charges. Review current AWS pricing, use least-privilege permissions, and delete resources when finished. Do not make the bucket public. The template keeps S3 Block Public Access enabled.

## Manual test event

For a direct Bronze Lambda test, use:

```json
{
  "bucket": "YOUR_DEPLOYED_BUCKET",
  "key": "incoming/sales.csv",
  "execution_id": "manual-test-001"
}
```

The deployed workflow is normally started by EventBridge from an S3 `Object Created` event. The Bronze Lambda also accepts the direct test-event shape above.

## Local tests

```bash
python -m unittest discover -s tests -v
```

The Lambda functions import `boto3`, which is available in the AWS Lambda Python runtime. For local execution of handlers, install `requirements.txt` and configure AWS credentials; unit tests do not require AWS access.

## Important implementation notes

- The pipeline does not overwrite the source file. Bronze stores a byte-for-byte copy.
- The EventBridge rule listens only to `incoming/`, so outputs do not recursively trigger the workflow.
- S3 event object keys are URL-decoded by the Bronze handler.
- The workflow records a success lineage entry after Gold succeeds. On task failure, it attempts to record failure lineage before returning a failed execution.
- A rejected row is kept separately for audit. The pipeline does not invent replacement values for missing sales amounts.
- For a production deployment, consider encryption with a customer-managed KMS key, retention/lifecycle policies, schema versioning, alert notifications, and stronger data-quality rules.


## Dashboard output

The Gold Lambda now writes a responsive HTML executive dashboard alongside the KPI JSON.
It includes:
- Bronze, Silver and Gold layer status cards with S3 object paths.
- Processing counts for input, valid, rejected and duplicate records.
- KPI cards for revenue, transactions and customer totals.
- CSS bar charts for daily revenue, revenue by customer, and customer city distribution.
- Curated sales/customer tables and a daily KPI table.

Open the generated `dashboard_<source-name>.html` object from the Gold S3 prefix (download it or use an authenticated S3 console preview workflow). The dashboard is generated separately for each input dataset. Sales uploads show sales KPIs and records; customer uploads show customer records and city distribution.
