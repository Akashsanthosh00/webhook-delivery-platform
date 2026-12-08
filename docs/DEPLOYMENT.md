# Deploying to AWS (ECS Fargate)

> The workflow and task definitions in this repo are **templates**. They have not been run against a
> live AWS account, so expect to adjust names, subnets and IAM on the first deploy.

## Target architecture

```
Internet -> ALB (HTTPS) -> ECS service "webhook-api"    (Fargate, 2 tasks, port 8000)
                           ECS service "webhook-worker" (Fargate, Celery thread pool)
                           ECS service "webhook-beat"   (Fargate, exactly 1 task)
                           RDS PostgreSQL 16            (private subnets)
                           ElastiCache Redis 7          (private subnets)
Images: ECR repository "webhook-platform".  Logs: CloudWatch "/ecs/webhook-platform".
```

Run **exactly one** beat task (two would just double the dispatch frequency; it is safe because of `SKIP LOCKED`, but wasteful). The API and worker scale horizontally.

## One-time setup

1. **Network:** a VPC with private subnets for tasks/RDS/Redis and public subnets for the ALB. Security groups: ALB → API on 8000; tasks → RDS 5432; tasks → Redis 6379.
2. **Data stores:** RDS PostgreSQL 16 and ElastiCache Redis 7 (Redis ≥ 5 is required for the rate limiter's Lua script).
3. **Secrets:** store as SSM parameters (SecureString) `/webhooks/DATABASE_URL` (`postgresql+psycopg://user:pass@host:5432/db`), `/webhooks/REDIS_URL`, `/webhooks/ADMIN_TOKEN`. The task definitions in `deploy/ecs/` reference them.
4. **IAM:** `webhookEcsExecutionRole` (managed `AmazonECSTaskExecutionRolePolicy` + `ssm:GetParameters` on `/webhooks/*`) and `webhookEcsTaskRole` (no permissions needed yet).
5. **ECR:** create repository `webhook-platform`. **CloudWatch:** log group `/ecs/webhook-platform`.
6. **ECS:** a cluster, then three services named `webhook-api` (attach to an ALB target group, health check path `/health`), `webhook-worker` and `webhook-beat`. Register the first task definitions from `deploy/ecs/*.json` after replacing `<REGION>` and `<ACCOUNT_ID>`.
7. **Prometheus/Grafana on AWS:** use Amazon Managed Prometheus/Grafana, or run Prometheus as another Fargate service. Scrape the API on `:8000/metrics` and the worker on `:9101`.

## GitHub Actions (OIDC, no stored AWS keys)

1. Create an IAM OIDC identity provider for `token.actions.githubusercontent.com` and a role that trusts your repository, with permissions for ECR push, `ecs:RegisterTaskDefinition`, `ecs:UpdateService`, `ecs:RunTask`, `ecs:Describe*` and `iam:PassRole` for the two task roles.
2. In the repository settings add:
   - Secret: `AWS_ROLE_ARN`
   - Variables: `AWS_REGION`, `ECR_REPOSITORY`, `ECS_CLUSTER`, `PRIVATE_SUBNETS` (comma-separated ids), `TASK_SECURITY_GROUP`, and finally `DEPLOY_ENABLED=true`.
3. Push to `main`. The workflow builds the image, pushes it tagged with the commit SHA, runs `alembic upgrade head` as a one-off Fargate task, then rolls out api, worker and beat.

## Production checklist

- `ALLOW_PRIVATE_TARGETS=false` (already the task-definition default). This is the SSRF guard.
- Put the API behind HTTPS (ACM certificate on the ALB). Restrict `/admin/*` (e.g. by path rule or internal ALB) and use a long random `ADMIN_TOKEN`.
- Keep `/metrics` off the public listener rule.
- Enable RDS backups; set a retention job for old `delivery_attempts` rows (they grow with traffic).
- Alert on: `webhook_deliveries{status="dead"}` growing, queue depth (`pending + retrying`) rising, delivery success ratio dropping.
