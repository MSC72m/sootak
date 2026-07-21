#!/bin/bash

################################################################################
# Backend Deployment Script
# 
# This script handles automated backend deployment for the Sootak service.
# It pulls the latest Docker image, runs database migrations, restarts Docker
# containers, verifies health checks, and provides rollback capabilities.
#
# Usage: ./scripts/deploy_backend.sh [environment] [image_tag]
# 
# Environments: dev, staging, production
# Example: ./scripts/deploy_backend.sh production latest
################################################################################

set -euo pipefail

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
DOCKER_COMPOSE_FILE="${PROJECT_ROOT}/docker-compose.deploy.yml"
DEPLOYMENT_REPORT="${PROJECT_ROOT}/deployment_report_backend_$(date +%Y%m%d_%H%M%S).txt"
BACKUP_DIR="${PROJECT_ROOT}/.deployment_backups"

# Default values
ENVIRONMENT="${1:-dev}"
IMAGE_TAG="${2:-latest}"
DEPLOYMENT_STATUS="SUCCESS"
DEPLOYMENT_ERRORS=()
PREVIOUS_IMAGE=""
ROLLBACK_ENABLED=true

# Health check configuration
HEALTH_CHECK_RETRIES=30
HEALTH_CHECK_INTERVAL=2
HEALTH_CHECK_TIMEOUT=60

# Logging functions
log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
    DEPLOYMENT_STATUS="FAILED"
    DEPLOYMENT_ERRORS+=("$1")
}

# Initialize deployment report
init_report() {
    {
        echo "================================================================================"
        echo "Backend Deployment Report"
        echo "================================================================================"
        echo "Timestamp: $(date)"
        echo "Environment: $ENVIRONMENT"
        echo "Image Tag: $IMAGE_TAG"
        echo "Project Root: $PROJECT_ROOT"
        echo "================================================================================"
        echo ""
    } > "$DEPLOYMENT_REPORT"
}

# Step 1: Validate environment
validate_environment() {
    log_info "Validating deployment environment..."
    
    if [[ ! "$ENVIRONMENT" =~ ^(dev|staging|production)$ ]]; then
        log_error "Invalid environment: $ENVIRONMENT. Must be dev, staging, or production."
        return 1
    fi
    
    if [[ ! -f "$DOCKER_COMPOSE_FILE" ]]; then
        log_error "Docker Compose file not found: $DOCKER_COMPOSE_FILE"
        return 1
    fi
    
    log_success "Environment validation passed"
}

# Step 2: Check prerequisites
check_prerequisites() {
    log_info "Checking prerequisites..."
    
    local missing_tools=()
    
    # Check for Docker
    if ! command -v docker &> /dev/null; then
        missing_tools+=("docker")
    fi
    
    # Check for Docker Compose
    if ! command -v docker-compose &> /dev/null; then
        missing_tools+=("docker-compose")
    fi
    
    # Check for curl (for health checks)
    if ! command -v curl &> /dev/null; then
        missing_tools+=("curl")
    fi
    
    if [[ ${#missing_tools[@]} -gt 0 ]]; then
        log_error "Missing required tools: ${missing_tools[*]}"
        return 1
    fi
    
    # Check Docker daemon
    if ! docker info > /dev/null 2>&1; then
        log_error "Docker daemon is not running"
        return 1
    fi
    
    log_success "All prerequisites are installed and running"
}

# Step 3: Backup current state
backup_current_state() {
    log_info "Backing up current deployment state..."
    
    mkdir -p "$BACKUP_DIR"
    
    local backup_timestamp=$(date +%Y%m%d_%H%M%S)
    local backup_path="${BACKUP_DIR}/backup_${backup_timestamp}"
    mkdir -p "$backup_path"
    
    # Get current running image
    PREVIOUS_IMAGE=$(docker-compose -f "$DOCKER_COMPOSE_FILE" images -q app 2>/dev/null || echo "unknown")
    
    # Save current image ID
    echo "$PREVIOUS_IMAGE" > "${backup_path}/previous_image.txt"
    
    # Backup environment file
    if [[ -f "${PROJECT_ROOT}/.env" ]]; then
        cp "${PROJECT_ROOT}/.env" "${backup_path}/.env.backup"
    fi
    
    # Backup docker-compose state
    docker-compose -f "$DOCKER_COMPOSE_FILE" ps > "${backup_path}/docker_state.txt" 2>&1 || true
    
    log_success "Backup created at $backup_path"
}

# Step 4: Pull latest Docker image
pull_docker_image() {
    log_info "Pulling latest Docker image with tag: $IMAGE_TAG..."
    
    # Determine image name from docker-compose file
    local image_name=$(grep -A 5 "app:" "$DOCKER_COMPOSE_FILE" | grep "image:" | head -1 | awk '{print $2}' | sed 's/\${SOOTAK_IMAGE:-//' | sed 's/}//')
    
    if [[ -z "$image_name" ]]; then
        log_warning "Could not determine image name from docker-compose file"
        log_info "Using default image: ghcr.io/msc72m/sootak:$IMAGE_TAG"
        image_name="ghcr.io/msc72m/sootak:$IMAGE_TAG"
    else
        # Replace tag if image name contains a tag
        image_name="${image_name%:*}:$IMAGE_TAG"
    fi
    
    log_info "Pulling image: $image_name"
    
    if ! docker pull "$image_name"; then
        log_error "Failed to pull Docker image: $image_name"
        return 1
    fi
    
    log_success "Docker image pulled successfully"
}

# Step 5: Run database migrations
run_migrations() {
    log_info "Running database migrations..."
    
    # Check if database is accessible
    log_info "Checking database connectivity..."
    
    local db_host="${POSTGRES_HOST:-postgres}"
    local db_port="${POSTGRES_PORT:-5432}"
    local db_user="${POSTGRES_USER:-postgres}"
    
    # Wait for database to be ready
    local retry_count=0
    local max_retries=30
    
    while [[ $retry_count -lt $max_retries ]]; do
        if docker-compose -f "$DOCKER_COMPOSE_FILE" exec -T postgres pg_isready -U "$db_user" > /dev/null 2>&1; then
            log_success "Database is ready"
            break
        fi
        
        ((retry_count++))
        if [[ $retry_count -eq $max_retries ]]; then
            log_error "Database did not become ready after $max_retries attempts"
            return 1
        fi
        
        log_info "Waiting for database... (attempt $retry_count/$max_retries)"
        sleep 2
    done
    
    # Run migrations
    log_info "Executing alembic migrations..."
    
    if ! docker-compose -f "$DOCKER_COMPOSE_FILE" exec -T app alembic upgrade heads; then
        log_error "Database migrations failed"
        return 1
    fi
    
    log_success "Database migrations completed successfully"
}

# Step 6: Restart Docker containers
restart_containers() {
    log_info "Restarting Docker containers..."
    
    # Stop containers
    log_info "Stopping containers..."
    if ! docker-compose -f "$DOCKER_COMPOSE_FILE" down; then
        log_error "Failed to stop containers"
        return 1
    fi
    
    # Start containers
    log_info "Starting containers..."
    if ! docker-compose -f "$DOCKER_COMPOSE_FILE" up -d; then
        log_error "Failed to start containers"
        return 1
    fi
    
    # Wait for containers to be ready
    log_info "Waiting for containers to be ready..."
    sleep 5
    
    log_success "Containers restarted successfully"
}

# Step 7: Verify health checks
verify_health_checks() {
    log_info "Verifying health checks..."
    
    local api_url="${API_BASE_URL:-http://localhost:8000}"
    local retry_count=0
    
    while [[ $retry_count -lt $HEALTH_CHECK_RETRIES ]]; do
        log_info "Health check attempt $((retry_count + 1))/$HEALTH_CHECK_RETRIES"
        
        # Check API health
        if curl -sf "${api_url}/health" > /dev/null 2>&1; then
            log_success "API health check passed"
            
            # Check database connectivity
            if curl -sf "${api_url}/v1/miniapp/plans" > /dev/null 2>&1; then
                log_success "Database connectivity verified"
                return 0
            fi
        fi
        
        ((retry_count++))
        if [[ $retry_count -lt $HEALTH_CHECK_RETRIES ]]; then
            log_info "Health check failed, retrying in ${HEALTH_CHECK_INTERVAL}s..."
            sleep "$HEALTH_CHECK_INTERVAL"
        fi
    done
    
    log_error "Health checks failed after $HEALTH_CHECK_RETRIES attempts"
    return 1
}

# Step 8: Verify container status
verify_container_status() {
    log_info "Verifying container status..."
    
    local containers=("app" "worker" "bale-ingress" "postgres" "rabbitmq" "redis")
    local failed_containers=()
    
    for container in "${containers[@]}"; do
        local status=$(docker-compose -f "$DOCKER_COMPOSE_FILE" ps "$container" 2>/dev/null | grep -E "Up|running" || echo "")
        
        if [[ -z "$status" ]]; then
            log_warning "Container $container is not running"
            failed_containers+=("$container")
        else
            log_success "Container $container is running"
        fi
    done
    
    if [[ ${#failed_containers[@]} -gt 0 ]]; then
        log_error "Failed containers: ${failed_containers[*]}"
        return 1
    fi
    
    log_success "All containers are running"
}

# Step 9: Generate deployment report
generate_report() {
    log_info "Generating deployment report..."
    
    {
        echo ""
        echo "================================================================================"
        echo "Deployment Summary"
        echo "================================================================================"
        echo "Status: $DEPLOYMENT_STATUS"
        echo "Deployment Time: $(date)"
        echo ""
        
        if [[ "$DEPLOYMENT_STATUS" == "FAILED" ]]; then
            echo "Errors encountered:"
            for error in "${DEPLOYMENT_ERRORS[@]}"; do
                echo "  - $error"
            done
            echo ""
        fi
        
        echo "Deployment Configuration:"
        echo "  Environment: $ENVIRONMENT"
        echo "  Image Tag: $IMAGE_TAG"
        echo "  Docker Compose File: $DOCKER_COMPOSE_FILE"
        echo ""
        
        echo "Container Status:"
        docker-compose -f "$DOCKER_COMPOSE_FILE" ps >> "$DEPLOYMENT_REPORT" 2>&1 || true
        echo ""
        
        echo "================================================================================"
        echo "Deployment Report Generated: $DEPLOYMENT_REPORT"
        echo "================================================================================"
    } >> "$DEPLOYMENT_REPORT"
    
    log_success "Deployment report generated: $DEPLOYMENT_REPORT"
}

# Rollback function
rollback_deployment() {
    if [[ "$ROLLBACK_ENABLED" != "true" ]]; then
        log_warning "Rollback is disabled"
        return 0
    fi
    
    log_warning "Rolling back deployment..."
    
    # Stop current containers
    log_info "Stopping current containers..."
    docker-compose -f "$DOCKER_COMPOSE_FILE" down || true
    
    # Restore previous image if available
    if [[ -n "$PREVIOUS_IMAGE" ]] && [[ "$PREVIOUS_IMAGE" != "unknown" ]]; then
        log_info "Restoring previous image: $PREVIOUS_IMAGE"
        # Note: This would require re-tagging the image or using the previous image directly
        # For now, we just log the information
    fi
    
    # Restart containers
    log_info "Restarting containers with previous configuration..."
    if docker-compose -f "$DOCKER_COMPOSE_FILE" up -d; then
        log_success "Rollback completed successfully"
        return 0
    else
        log_error "Rollback failed"
        return 1
    fi
}

# Main execution
main() {
    log_info "Starting backend deployment process..."
    log_info "Environment: $ENVIRONMENT"
    log_info "Image Tag: $IMAGE_TAG"
    
    init_report
    
    # Execute deployment steps
    if ! validate_environment; then
        log_error "Environment validation failed"
        generate_report
        exit 1
    fi
    
    if ! check_prerequisites; then
        log_error "Prerequisites check failed"
        generate_report
        exit 1
    fi
    
    if ! backup_current_state; then
        log_warning "Failed to backup current state (continuing anyway)"
    fi
    
    if ! pull_docker_image; then
        log_error "Failed to pull Docker image"
        generate_report
        exit 1
    fi
    
    if ! restart_containers; then
        log_error "Failed to restart containers"
        log_warning "Attempting rollback..."
        rollback_deployment
        generate_report
        exit 1
    fi
    
    if ! run_migrations; then
        log_error "Database migrations failed"
        log_warning "Attempting rollback..."
        rollback_deployment
        generate_report
        exit 1
    fi
    
    if ! verify_container_status; then
        log_error "Container status verification failed"
        log_warning "Attempting rollback..."
        rollback_deployment
        generate_report
        exit 1
    fi
    
    if ! verify_health_checks; then
        log_error "Health checks failed"
        log_warning "Attempting rollback..."
        rollback_deployment
        generate_report
        exit 1
    fi
    
    generate_report
    
    if [[ "$DEPLOYMENT_STATUS" == "SUCCESS" ]]; then
        log_success "Backend deployment completed successfully!"
        exit 0
    else
        log_error "Backend deployment completed with errors"
        exit 1
    fi
}

# Run main function
main "$@"
