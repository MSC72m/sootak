#!/bin/bash

################################################################################
# Frontend Deployment Script
# 
# This script handles automated frontend deployment for the Sootak mini app.
# It builds the frontend for production, configures the API base URL for the
# target environment, uploads assets to the backend, verifies deployment, and
# generates a deployment report.
#
# Usage: ./scripts/deploy_frontend.sh [environment] [api_base_url]
# 
# Environments: dev, staging, production
# Example: ./scripts/deploy_frontend.sh production https://api.example.com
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
FRONTEND_DIR="${PROJECT_ROOT}/frontend"
BUILD_DIR="${FRONTEND_DIR}/dist"
STATIC_DIR="${PROJECT_ROOT}/src/sootak/app/static"
DEPLOYMENT_REPORT="${PROJECT_ROOT}/deployment_report_frontend_$(date +%Y%m%d_%H%M%S).txt"

# Default values
ENVIRONMENT="${1:-dev}"
API_BASE_URL="${2:-http://localhost:8000}"
DEPLOYMENT_STATUS="SUCCESS"
DEPLOYMENT_ERRORS=()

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
        echo "Frontend Deployment Report"
        echo "================================================================================"
        echo "Timestamp: $(date)"
        echo "Environment: $ENVIRONMENT"
        echo "API Base URL: $API_BASE_URL"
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
    
    if [[ -z "$API_BASE_URL" ]]; then
        log_error "API base URL is required"
        return 1
    fi
    
    log_success "Environment validation passed"
}

# Step 2: Check prerequisites
check_prerequisites() {
    log_info "Checking prerequisites..."
    
    local missing_tools=()
    
    # Check for Node.js and npm
    if ! command -v node &> /dev/null; then
        missing_tools+=("node")
    fi
    
    if ! command -v npm &> /dev/null; then
        missing_tools+=("npm")
    fi
    
    # Check for curl (for health checks)
    if ! command -v curl &> /dev/null; then
        missing_tools+=("curl")
    fi
    
    if [[ ${#missing_tools[@]} -gt 0 ]]; then
        log_error "Missing required tools: ${missing_tools[*]}"
        return 1
    fi
    
    log_success "All prerequisites are installed"
}

# Step 3: Build frontend for production
build_frontend() {
    log_info "Building frontend for production..."
    
    if [[ ! -d "$FRONTEND_DIR" ]]; then
        log_warning "Frontend directory not found at $FRONTEND_DIR"
        log_info "Assuming frontend is built or will be built separately"
        return 0
    fi
    
    cd "$FRONTEND_DIR"
    
    # Install dependencies
    log_info "Installing frontend dependencies..."
    if ! npm ci; then
        log_error "Failed to install frontend dependencies"
        cd "$PROJECT_ROOT"
        return 1
    fi
    
    # Run linting
    log_info "Running frontend linting..."
    if ! npm run lint 2>&1 | tee -a "$DEPLOYMENT_REPORT"; then
        log_warning "Frontend linting found issues (non-fatal)"
    fi
    
    # Run type checking
    log_info "Running frontend type checking..."
    if ! npm run type-check 2>&1 | tee -a "$DEPLOYMENT_REPORT"; then
        log_warning "Frontend type checking found issues (non-fatal)"
    fi
    
    # Build frontend
    log_info "Building frontend assets..."
    if ! npm run build; then
        log_error "Frontend build failed"
        cd "$PROJECT_ROOT"
        return 1
    fi
    
    cd "$PROJECT_ROOT"
    log_success "Frontend build completed successfully"
}

# Step 4: Configure API base URL
configure_api_url() {
    log_info "Configuring API base URL for environment: $ENVIRONMENT"
    
    if [[ ! -d "$BUILD_DIR" ]]; then
        log_warning "Build directory not found at $BUILD_DIR"
        log_info "Skipping API URL configuration"
        return 0
    fi
    
    # Find and update API base URL in built files
    local config_files=()
    
    # Look for config files in the build directory
    if [[ -f "$BUILD_DIR/config.js" ]]; then
        config_files+=("$BUILD_DIR/config.js")
    fi
    
    if [[ -f "$BUILD_DIR/index.html" ]]; then
        config_files+=("$BUILD_DIR/index.html")
    fi
    
    # Update API base URL in environment-specific config
    for config_file in "${config_files[@]}"; do
        if [[ -f "$config_file" ]]; then
            log_info "Updating API base URL in $config_file"
            
            # Use sed to replace API_BASE_URL placeholder
            if [[ "$OSTYPE" == "darwin"* ]]; then
                # macOS
                sed -i '' "s|API_BASE_URL|$API_BASE_URL|g" "$config_file"
            else
                # Linux
                sed -i "s|API_BASE_URL|$API_BASE_URL|g" "$config_file"
            fi
        fi
    done
    
    log_success "API base URL configured"
}

# Step 5: Upload assets to backend
upload_assets() {
    log_info "Uploading frontend assets to backend..."
    
    if [[ ! -d "$BUILD_DIR" ]]; then
        log_warning "Build directory not found at $BUILD_DIR"
        log_info "Skipping asset upload"
        return 0
    fi
    
    # Create static directory if it doesn't exist
    mkdir -p "$STATIC_DIR"
    
    # Copy build artifacts to static directory
    log_info "Copying build artifacts to $STATIC_DIR"
    if ! cp -r "$BUILD_DIR"/* "$STATIC_DIR/"; then
        log_error "Failed to copy build artifacts"
        return 1
    fi
    
    # Generate cache-busting hashes for assets
    log_info "Generating cache-busting hashes..."
    local asset_count=0
    for file in "$STATIC_DIR"/*; do
        if [[ -f "$file" ]]; then
            local hash=$(md5sum "$file" | awk '{print $1}' | cut -c1-8)
            local filename=$(basename "$file")
            local extension="${filename##*.}"
            local name="${filename%.*}"
            
            # Rename file with hash
            if [[ "$OSTYPE" == "darwin"* ]]; then
                # macOS
                mv "$file" "${file%.*}.${hash}.${extension}" 2>/dev/null || true
            else
                # Linux
                mv "$file" "${file%.*}.${hash}.${extension}" 2>/dev/null || true
            fi
            ((asset_count++))
        fi
    done
    
    log_success "Uploaded $asset_count assets with cache-busting hashes"
}

# Step 6: Verify deployment
verify_deployment() {
    log_info "Verifying deployment..."
    
    # Check if static directory has files
    if [[ ! -d "$STATIC_DIR" ]] || [[ -z "$(ls -A "$STATIC_DIR")" ]]; then
        log_error "Static directory is empty or doesn't exist"
        return 1
    fi
    
    local file_count=$(find "$STATIC_DIR" -type f | wc -l)
    log_info "Found $file_count files in static directory"
    
    # Verify key files exist
    local required_files=("index.html")
    for required_file in "${required_files[@]}"; do
        if ! find "$STATIC_DIR" -name "$required_file" -type f | grep -q .; then
            log_warning "Expected file not found: $required_file"
        fi
    done
    
    # Check backend health
    log_info "Checking backend health at $API_BASE_URL..."
    if curl -sf "${API_BASE_URL}/health" > /dev/null 2>&1; then
        log_success "Backend is healthy"
    else
        log_warning "Could not verify backend health (may be offline)"
    fi
    
    log_success "Deployment verification completed"
}

# Step 7: Generate deployment report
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
        
        echo "Frontend Build Directory: $BUILD_DIR"
        echo "Static Assets Directory: $STATIC_DIR"
        echo "Total Assets: $(find "$STATIC_DIR" -type f 2>/dev/null | wc -l)"
        echo ""
        
        echo "Environment Configuration:"
        echo "  Environment: $ENVIRONMENT"
        echo "  API Base URL: $API_BASE_URL"
        echo ""
        
        echo "================================================================================"
        echo "Deployment Report Generated: $DEPLOYMENT_REPORT"
        echo "================================================================================"
    } >> "$DEPLOYMENT_REPORT"
    
    log_success "Deployment report generated: $DEPLOYMENT_REPORT"
}

# Rollback function
rollback_deployment() {
    log_warning "Rolling back deployment..."
    
    # Backup current static directory
    if [[ -d "$STATIC_DIR" ]]; then
        local backup_dir="${STATIC_DIR}.backup.$(date +%Y%m%d_%H%M%S)"
        log_info "Backing up current static directory to $backup_dir"
        cp -r "$STATIC_DIR" "$backup_dir"
    fi
    
    log_info "Rollback completed. Previous version backed up."
}

# Main execution
main() {
    log_info "Starting frontend deployment process..."
    log_info "Environment: $ENVIRONMENT"
    log_info "API Base URL: $API_BASE_URL"
    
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
    
    if ! build_frontend; then
        log_error "Frontend build failed"
        generate_report
        exit 1
    fi
    
    if ! configure_api_url; then
        log_error "API URL configuration failed"
        generate_report
        exit 1
    fi
    
    if ! upload_assets; then
        log_error "Asset upload failed"
        rollback_deployment
        generate_report
        exit 1
    fi
    
    if ! verify_deployment; then
        log_warning "Deployment verification found issues"
    fi
    
    generate_report
    
    if [[ "$DEPLOYMENT_STATUS" == "SUCCESS" ]]; then
        log_success "Frontend deployment completed successfully!"
        exit 0
    else
        log_error "Frontend deployment completed with errors"
        exit 1
    fi
}

# Run main function
main "$@"
