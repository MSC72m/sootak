# Test Checklist

This document provides checklists for running tests before deployment, verifying deployment, and monitoring after deployment.

## Pre-Deployment Test Checklist

Use this checklist before deploying to production to ensure code quality and stability.

### Local Testing

- [ ] **Run all tests locally**
  ```bash
  pytest
  ```
  - [ ] All tests pass
  - [ ] No test failures or errors
  - [ ] No warnings

- [ ] **Run unit tests**
  ```bash
  pytest -m unit
  ```
  - [ ] All unit tests pass
  - [ ] Execution time < 30 seconds

- [ ] **Run integration tests**
  ```bash
  pytest -m integration
  ```
  - [ ] All integration tests pass
  - [ ] Execution time < 2 minutes
  - [ ] Database is clean after tests

- [ ] **Run security tests**
  ```bash
  pytest -m security
  ```
  - [ ] All security tests pass
  - [ ] No security vulnerabilities detected

- [ ] **Run end-to-end tests**
  ```bash
  pytest -m e2e
  ```
  - [ ] All E2E tests pass
  - [ ] Complete user journeys work correctly

### Code Quality

- [ ] **Run linting**
  ```bash
  ruff check src/
  ```
  - [ ] No linting errors
  - [ ] No style violations

- [ ] **Run type checking**
  ```bash
  mypy src/
  ```
  - [ ] No type errors
  - [ ] All types are properly annotated

- [ ] **Check test coverage**
  ```bash
  pytest --cov=src/sootak --cov-report=term-missing
  ```
  - [ ] Auth module coverage ≥ 80%
  - [ ] Billing module coverage ≥ 80%
  - [ ] API endpoints coverage ≥ 70%
  - [ ] Overall coverage ≥ 60%

### Database

- [ ] **Test database migrations**
  ```bash
  alembic upgrade heads
  ```
  - [ ] All migrations apply successfully
  - [ ] No migration errors
  - [ ] Database schema is correct

- [ ] **Verify database cleanup**
  - [ ] Test database is clean after tests
  - [ ] No orphaned test data
  - [ ] No locks or connections remaining

### Dependencies

- [ ] **Check for security vulnerabilities**
  ```bash
  pip audit
  ```
  - [ ] No critical vulnerabilities
  - [ ] No high-severity vulnerabilities

- [ ] **Verify all dependencies are pinned**
  - [ ] No floating version constraints
  - [ ] All versions are explicit

### Documentation

- [ ] **Verify documentation is up-to-date**
  - [ ] README.md is current
  - [ ] API documentation is accurate
  - [ ] Deployment guide is current
  - [ ] Testing guide is current

## Deployment Verification Checklist

Use this checklist after deploying to verify the deployment was successful.

### Pre-Deployment Verification

- [ ] **Backup current deployment**
  - [ ] Database backup created
  - [ ] Current Docker image tagged
  - [ ] Rollback plan documented

### Deployment Steps

- [ ] **Run deployment script**
  ```bash
  ./scripts/deploy_backend.sh
  ```
  - [ ] Script completes without errors
  - [ ] No deployment warnings

- [ ] **Verify Docker containers**
  ```bash
  docker-compose ps
  ```
  - [ ] All containers are running
  - [ ] No containers in error state
  - [ ] All ports are accessible

- [ ] **Check application logs**
  ```bash
  docker-compose logs app
  ```
  - [ ] No error messages
  - [ ] No warning messages
  - [ ] Application started successfully

### Health Checks

- [ ] **Verify health endpoint**
  ```bash
  curl http://localhost:8000/health
  ```
  - [ ] Returns 200 OK
  - [ ] Response contains expected fields
  - [ ] Database connection is healthy

- [ ] **Verify API endpoints**
  ```bash
  curl http://localhost:8000/v1/miniapp/auth/exchange
  ```
  - [ ] Endpoints are accessible
  - [ ] Endpoints return expected responses
  - [ ] No 500 errors

- [ ] **Verify database connection**
  ```bash
  curl http://localhost:8000/health
  ```
  - [ ] Database is connected
  - [ ] Database is responsive
  - [ ] No connection errors

### Functionality Verification

- [ ] **Test authentication flow**
  - [ ] InitData validation works
  - [ ] Token generation works
  - [ ] Token validation works
  - [ ] Token revocation works

- [ ] **Test billing flow**
  - [ ] Credit balance retrieval works
  - [ ] Credit addition works
  - [ ] Credit deduction works
  - [ ] Transaction creation works

- [ ] **Test API endpoints**
  - [ ] GET /v1/miniapp/balance returns 200
  - [ ] GET /v1/miniapp/plans returns 200
  - [ ] GET /v1/miniapp/transactions returns 200
  - [ ] POST /v1/miniapp/auth/exchange returns 200

### Performance Verification

- [ ] **Check response times**
  - [ ] API responses < 500ms
  - [ ] Database queries < 100ms
  - [ ] No timeout errors

- [ ] **Check resource usage**
  - [ ] CPU usage < 80%
  - [ ] Memory usage < 80%
  - [ ] Disk usage < 80%

### Security Verification

- [ ] **Verify HTTPS is enabled**
  - [ ] All endpoints use HTTPS
  - [ ] SSL certificate is valid
  - [ ] No mixed content warnings

- [ ] **Verify authentication is working**
  - [ ] Unauthenticated requests are rejected
  - [ ] Invalid tokens are rejected
  - [ ] Expired tokens are rejected

- [ ] **Verify no secrets are exposed**
  - [ ] No API keys in logs
  - [ ] No database credentials in logs
  - [ ] No JWT secrets in logs

## Post-Deployment Monitoring Checklist

Use this checklist to monitor the deployment after it goes live.

### Immediate Monitoring (First Hour)

- [ ] **Monitor error rates**
  - [ ] Error rate < 1%
  - [ ] No spike in 500 errors
  - [ ] No spike in 401/403 errors

- [ ] **Monitor application logs**
  - [ ] No error messages
  - [ ] No warning messages
  - [ ] Application is stable

- [ ] **Monitor database**
  - [ ] Database is responsive
  - [ ] No slow queries
  - [ ] No connection pool exhaustion

- [ ] **Monitor user activity**
  - [ ] Users can authenticate
  - [ ] Users can access features
  - [ ] No user-reported issues

### Ongoing Monitoring (First Day)

- [ ] **Monitor performance metrics**
  - [ ] API response times are normal
  - [ ] Database query times are normal
  - [ ] No performance degradation

- [ ] **Monitor resource usage**
  - [ ] CPU usage is stable
  - [ ] Memory usage is stable
  - [ ] Disk usage is stable

- [ ] **Monitor error rates**
  - [ ] Error rate remains < 1%
  - [ ] No increase in specific error types
  - [ ] No cascading failures

- [ ] **Monitor user feedback**
  - [ ] No user-reported issues
  - [ ] No support tickets related to deployment
  - [ ] Users report normal functionality

### Extended Monitoring (First Week)

- [ ] **Review error logs**
  - [ ] Identify any patterns
  - [ ] Address any recurring errors
  - [ ] Document any issues

- [ ] **Review performance metrics**
  - [ ] Identify any performance issues
  - [ ] Optimize slow queries if needed
  - [ ] Scale resources if needed

- [ ] **Review user activity**
  - [ ] Monitor usage patterns
  - [ ] Identify any anomalies
  - [ ] Address any issues

- [ ] **Review security logs**
  - [ ] Check for suspicious activity
  - [ ] Verify no unauthorized access
  - [ ] Review authentication failures

### Rollback Decision

If critical issues are detected:

- [ ] **Assess severity**
  - [ ] Is the issue critical?
  - [ ] Are users affected?
  - [ ] Can it be fixed quickly?

- [ ] **Decide on rollback**
  - [ ] Rollback if critical
  - [ ] Rollback if affecting users
  - [ ] Rollback if cannot be fixed quickly

- [ ] **Execute rollback**
  ```bash
  ./scripts/deploy_backend.sh --rollback
  ```
  - [ ] Rollback completes successfully
  - [ ] Application is stable
  - [ ] Users can access features

- [ ] **Post-rollback verification**
  - [ ] Application is stable
  - [ ] Error rates are normal
  - [ ] Users can access features
  - [ ] Document what went wrong

## Automated Testing in CI/CD

The following tests run automatically in CI/CD:

### On Pull Request

- [ ] Linting (ruff)
- [ ] Type checking (mypy)
- [ ] Unit tests
- [ ] Integration tests
- [ ] Security tests
- [ ] Test coverage reporting
- [ ] Frontend build

### On Merge to Main

- [ ] All CI checks pass
- [ ] Code review approved
- [ ] Coverage thresholds met

### On Release Tag

- [ ] All CI checks pass
- [ ] Docker image built
- [ ] Docker image published
- [ ] Deployment ready

## Quick Reference

### Run All Tests
```bash
pytest
```

### Run Specific Test Category
```bash
pytest -m unit          # Unit tests
pytest -m integration   # Integration tests
pytest -m e2e          # End-to-end tests
pytest -m security     # Security tests
```

### Check Coverage
```bash
pytest --cov=src/sootak --cov-report=html
```

### Run Linting
```bash
ruff check src/
```

### Run Type Checking
```bash
mypy src/
```

### Deploy
```bash
./scripts/deploy_backend.sh
```

### Rollback
```bash
./scripts/deploy_backend.sh --rollback
```

### Check Health
```bash
curl http://localhost:8000/health
```

### View Logs
```bash
docker-compose logs -f app
```
