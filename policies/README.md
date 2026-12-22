# IAM and security notes

The SAM template creates execution roles and policies for the Lambda functions and Step Functions.

- Lambda functions receive CloudWatch Logs permissions.
- Bronze can read from `incoming/` and write to `bronze/`.
- Silver can read from `bronze/` and write to `silver/` and `rejected/`.
- Gold can read from `silver/` and write to `gold/`.
- Lineage can write to `lineage/`.
- Step Functions can invoke the four Lambda functions.
- EventBridge can start the state machine.

Review the generated policies before production use. Avoid wildcard permissions outside the specific bucket and prefixes. Keep S3 Block Public Access enabled.
