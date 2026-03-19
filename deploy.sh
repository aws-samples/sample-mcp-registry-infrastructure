#!/bin/bash

# MCP Registry Infrastructure Deploy Script
# This script deploys the MCP Registry infrastructure using CloudFormation
# and manages registry file uploads to S3 with CloudFront cache invalidation.

set -eo pipefail

# Exit codes
EXIT_SUCCESS=0
EXIT_INVALID_ARGS=1
EXIT_CFN_FAILED=2
EXIT_S3_FAILED=3
EXIT_INVALIDATION_FAILED=4
EXIT_DELETE_FAILED=5

# Script configuration - Required parameters
STACK_NAME=""
REGISTRY_FILE=""
MODE="public"
DELETE_MODE=false
SKIP_VALIDATION=false

# Script configuration - Optional parameters
ALLOWED_IPS=""
REGION="us-east-1"

# Script directory (for locating CloudFormation template)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# CloudFormation stack outputs (populated after deployment)
BUCKET_NAME=""
DISTRIBUTION_ID=""
DISTRIBUTION_DOMAIN=""
REGISTRY_URL=""
SIGNED_REGISTRY_URL=""

#######################################
# Display usage information
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Writes usage information to stdout
#######################################
usage() {
    cat << EOF
Usage: $(basename "$0") [OPTIONS]

Deploy MCP Registry Infrastructure using CloudFormation.

Required Options:
  --stack-name <name>       CloudFormation stack name
  --registry-file <path>    Path to mcp-registry.json file (not required for --delete)
  --mode <public|restricted|signed> Access mode (not required for --delete)
                            public     - No access restrictions
                            restricted - WAF IP filtering (requires --allowed-ips)
                            signed     - CloudFront signed URL authentication

Optional Options:
  --allowed-ips <cidrs>     Comma-separated CIDR ranges (required if mode=restricted,
                            optional with mode=signed for defense-in-depth)
  --region <region>         AWS region (default: us-east-1)
  --skip-validation         Skip registry file schema validation before upload
  --delete                  Delete the stack and all resources
  -h, --help                Display this help message

Exit Codes:
  0 - Success
  1 - Invalid arguments
  2 - CloudFormation deployment failed
  3 - S3 upload failed
  4 - CloudFront invalidation failed
  5 - Stack deletion failed

Examples:
  # Deploy in public mode
  $(basename "$0") --stack-name my-registry --registry-file ./mcp-registry.json --mode public

  # Deploy in restricted mode with IP filtering
  $(basename "$0") --stack-name my-registry --registry-file ./mcp-registry.json --mode restricted --allowed-ips "10.0.0.0/8,192.168.1.0/24"

  # Deploy in signed URL mode
  $(basename "$0") --stack-name my-registry --registry-file ./mcp-registry.json --mode signed

  # Deploy in signed URL mode with IP filtering (defense-in-depth)
  $(basename "$0") --stack-name my-registry --registry-file ./mcp-registry.json --mode signed --allowed-ips "10.0.0.0/8,192.168.1.0/24"

  # Deploy to a specific region
  $(basename "$0") --stack-name my-registry --registry-file ./mcp-registry.json --mode public --region eu-west-1

  # Delete a deployed stack
  $(basename "$0") --stack-name my-registry --delete

EOF
}

#######################################
# Log an error message to stderr
# Globals:
#   None
# Arguments:
#   $1 - Error message
# Outputs:
#   Writes error message to stderr
#######################################
error() {
    echo "ERROR: $1" >&2
}

#######################################
# Log a warning message to stderr
# Globals:
#   None
# Arguments:
#   $1 - Warning message
# Outputs:
#   Writes warning message to stderr
#######################################
warn() {
    echo "WARNING: $1" >&2
}

#######################################
# Log an info message to stdout
# Globals:
#   None
# Arguments:
#   $1 - Info message
# Outputs:
#   Writes info message to stdout
#######################################
info() {
    echo "INFO: $1"
}

#######################################
# Parse command-line arguments
# Globals:
#   STACK_NAME
#   REGISTRY_FILE
#   MODE
#   ALLOWED_IPS
#   REGION
# Arguments:
#   $@ - Command-line arguments
# Returns:
#   0 on success, exits with EXIT_INVALID_ARGS on failure
#######################################
parse_arguments() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --stack-name)
                if [[ -z "$2" || "$2" == --* ]]; then
                    error "Option --stack-name requires a value"
                    exit $EXIT_INVALID_ARGS
                fi
                STACK_NAME="$2"
                shift 2
                ;;
            --registry-file)
                if [[ -z "$2" || "$2" == --* ]]; then
                    error "Option --registry-file requires a value"
                    exit $EXIT_INVALID_ARGS
                fi
                REGISTRY_FILE="$2"
                shift 2
                ;;
            --mode)
                if [[ -z "$2" || "$2" == --* ]]; then
                    error "Option --mode requires a value"
                    exit $EXIT_INVALID_ARGS
                fi
                MODE="$2"
                shift 2
                ;;
            --allowed-ips)
                if [[ -z "$2" || "$2" == --* ]]; then
                    error "Option --allowed-ips requires a value"
                    exit $EXIT_INVALID_ARGS
                fi
                ALLOWED_IPS="$2"
                shift 2
                ;;
            --region)
                if [[ -z "$2" || "$2" == --* ]]; then
                    error "Option --region requires a value"
                    exit $EXIT_INVALID_ARGS
                fi
                REGION="$2"
                shift 2
                ;;
            --delete)
                DELETE_MODE=true
                shift
                ;;
            --skip-validation)
                SKIP_VALIDATION=true
                shift
                ;;
            -h|--help)
                usage
                exit $EXIT_SUCCESS
                ;;
            *)
                error "Unknown option: $1"
                usage
                exit $EXIT_INVALID_ARGS
                ;;
        esac
    done
}

#######################################
# Validate required parameters
# Globals:
#   STACK_NAME
#   REGISTRY_FILE
#   MODE
#   ALLOWED_IPS
#   DELETE_MODE
# Arguments:
#   None
# Returns:
#   0 on success, exits with EXIT_INVALID_ARGS on failure
#######################################
validate_parameters() {
    local has_error=false

    # Validate required parameters
    if [[ -z "$STACK_NAME" ]]; then
        error "Missing required parameter: --stack-name"
        has_error=true
    fi

    # For delete mode, only stack name is required
    if [[ "$DELETE_MODE" == true ]]; then
        if [[ "$has_error" == true ]]; then
            echo ""
            usage
            exit $EXIT_INVALID_ARGS
        fi
        info "Delete mode - will remove stack: $STACK_NAME"
        return 0
    fi

    if [[ -z "$REGISTRY_FILE" ]]; then
        error "Missing required parameter: --registry-file"
        has_error=true
    fi

    if [[ -z "$MODE" ]]; then
        error "Missing required parameter: --mode"
        has_error=true
    fi

    # Validate mode value
    if [[ "$MODE" != "public" && "$MODE" != "restricted" && "$MODE" != "signed" ]]; then
        error "Invalid mode: '$MODE'. Must be 'public', 'restricted', or 'signed'"
        has_error=true
    fi

    # Validate registry file exists
    if [[ -n "$REGISTRY_FILE" && ! -f "$REGISTRY_FILE" ]]; then
        error "Registry file not found: $REGISTRY_FILE"
        has_error=true
    fi

    # Warn if restricted mode without allowed IPs
    if [[ "$MODE" == "restricted" && -z "$ALLOWED_IPS" ]]; then
        warn "Mode is 'restricted' but --allowed-ips not provided. Using default (all IPs allowed)."
    fi

    if [[ "$has_error" == true ]]; then
        echo ""
        usage
        exit $EXIT_INVALID_ARGS
    fi

    # Display configuration
    info "Configuration:"
    info "  Stack Name:    $STACK_NAME"
    info "  Registry File: $REGISTRY_FILE"
    info "  Mode:          $MODE"
    info "  Region:        $REGION"
    if [[ -n "$ALLOWED_IPS" ]]; then
        info "  Allowed IPs:   $ALLOWED_IPS"
    fi
}

#######################################
# Validate registry file against MCP schema
# Globals:
#   REGISTRY_FILE
#   SCRIPT_DIR
# Arguments:
#   None
# Returns:
#   0 on success, exits with EXIT_INVALID_ARGS on failure
#######################################
validate_registry() {
    local validator="${SCRIPT_DIR}/validate_registry.py"

    if [[ ! -f "$validator" ]]; then
        warn "Validation script not found: $validator — skipping schema validation"
        return 0
    fi

    info "Validating registry file against MCP schema..."
    if ! uv run --with jsonschema python "$validator" "$REGISTRY_FILE"; then
        error "Registry validation failed. Fix the errors above or use --skip-validation to bypass."
        exit $EXIT_INVALID_ARGS
    fi
    info "Registry validation passed"
}

#######################################
# Inject lambda_handler/index.py into the CloudFormation template
# Replaces the __LAMBDA_CODE_PLACEHOLDER__ in the ZipFile block with
# the actual Lambda code from lambda_handler/index.py. This ensures
# a single source of truth for the Lambda code (C3 from code review).
#
# The function:
#   1. Reads lambda_handler/index.py
#   2. Rewrites the local import (from lambda_handler import cfnresponse -> import cfnresponse)
#   3. Strips nosec comments (not relevant in Lambda runtime)
#   4. Indents each line with 10 spaces for YAML ZipFile block
#   5. Writes a prepared template to a temp file
#
# Globals:
#   SCRIPT_DIR
# Arguments:
#   $1 - Path to the source template file
# Outputs:
#   Prints the path to the prepared template file (caller must clean up)
# Returns:
#   0 on success, exits with EXIT_CFN_FAILED on failure
#######################################
inject_lambda_code() {
    local source_template="$1"
    local lambda_source="${SCRIPT_DIR}/lambda_handler/index.py"
    local prepared_template
    prepared_template=$(mktemp "${TMPDIR:-/tmp}/mcp-registry-cfn-XXXXXXXX")
    mv "$prepared_template" "${prepared_template}.yaml"
    prepared_template="${prepared_template}.yaml"

    if [[ ! -f "$lambda_source" ]]; then
        error "Lambda source not found: $lambda_source"
        exit $EXIT_CFN_FAILED
    fi

    echo "INFO: Injecting lambda_handler/index.py into CloudFormation template..." >&2

    # Use Python to perform the injection — it handles multiline content cleanly.
    # The script:
    #   1. Reads lambda_handler/index.py
    #   2. Rewrites the local package import to Lambda runtime import
    #   3. Strips nosec comments (bandit markers not relevant in Lambda)
    #   4. Indents each line with 10 spaces for YAML ZipFile block
    #   5. Replaces the placeholder in the template with ZipFile: | + indented code
    python3 - "$source_template" "$lambda_source" "$prepared_template" << 'INJECT_EOF'
import sys, re

template_path, lambda_path, output_path = sys.argv[1], sys.argv[2], sys.argv[3]

with open(lambda_path, 'r') as f:
    code = f.read()

# Rewrite local import to Lambda runtime import
code = code.replace('from lambda_handler import cfnresponse', 'import cfnresponse')

# Strip nosec comments
code = re.sub(r'  # nosec B\d+ - .*$', '', code, flags=re.MULTILINE)

# Indent each line with 10 spaces for YAML ZipFile block
indented_lines = []
for line in code.splitlines():
    if line.strip():
        indented_lines.append('          ' + line)
    else:
        indented_lines.append('')
indented_code = '\n'.join(indented_lines)

with open(template_path, 'r') as f:
    template = f.read()

# Replace the placeholder line
template = template.replace(
    'ZipFile: "__LAMBDA_CODE_PLACEHOLDER__"',
    'ZipFile: |\n' + indented_code
)

with open(output_path, 'w') as f:
    f.write(template)
INJECT_EOF

    if [[ ! -s "$prepared_template" ]]; then
        error "Failed to generate prepared template"
        rm -f "$prepared_template"
        exit $EXIT_CFN_FAILED
    fi

    echo "INFO: Lambda code injected successfully" >&2
    echo "$prepared_template"
}

#######################################
# Deploy CloudFormation stack
# Globals:
#   STACK_NAME
#   MODE
#   ALLOWED_IPS
#   REGION
#   SCRIPT_DIR
#   BUCKET_NAME (output)
#   DISTRIBUTION_ID (output)
#   DISTRIBUTION_DOMAIN (output)
#   REGISTRY_URL (output)
# Arguments:
#   None
# Returns:
#   0 on success, exits with EXIT_CFN_FAILED on failure
#######################################
deploy_stack() {
    local template_file="${SCRIPT_DIR}/mcp-registry-infrastructure.yaml"
    
    # Verify template file exists
    if [[ ! -f "$template_file" ]]; then
        error "CloudFormation template not found: $template_file"
        exit $EXIT_CFN_FAILED
    fi

    # Inject Lambda code from lambda_handler/index.py into the template (C3: single source of truth)
    local prepared_template
    prepared_template=$(inject_lambda_code "$template_file")
    # Use the prepared template for deployment; clean up on exit
    trap "rm -f '$prepared_template'" EXIT
    
    info "Deploying CloudFormation stack: $STACK_NAME"
    
    # Build parameter overrides as array to prevent word splitting (Probe scan: semgrep unquoted-variable-expansion)
    local -a param_overrides=()
    
    if [[ "$MODE" == "signed" ]]; then
        param_overrides+=("SignedURLMode=enabled")
        # If allowed-ips also provided, add WAF params for defense-in-depth
        if [[ -n "$ALLOWED_IPS" ]]; then
            param_overrides+=("IPRestrictionMode=restricted" "AllowedIPAddresses=${ALLOWED_IPS}")
        fi
    else
        param_overrides+=("IPRestrictionMode=${MODE}")
        if [[ -n "$ALLOWED_IPS" ]]; then
            param_overrides+=("AllowedIPAddresses=${ALLOWED_IPS}")
        fi
    fi
    
    # Deploy the CloudFormation stack
    # The deploy command is idempotent - it creates or updates the stack (Requirement 2.1, 2.4)
    # The deploy command waits for completion by default (Requirement 2.9)
    if ! aws cloudformation deploy \
        --stack-name "$STACK_NAME" \
        --template-file "$prepared_template" \
        --region "$REGION" \
        --capabilities CAPABILITY_IAM \
        --parameter-overrides "${param_overrides[@]}" \
        --no-fail-on-empty-changeset; then
        error "CloudFormation deployment failed"
        exit $EXIT_CFN_FAILED
    fi
    
    info "CloudFormation stack deployed successfully"
    
    # Extract stack outputs for use by subsequent functions
    info "Retrieving stack outputs..."
    
    local outputs
    if ! outputs=$(aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --query 'Stacks[0].Outputs' \
        --output json 2>&1); then
        error "Failed to retrieve stack outputs: $outputs"
        exit $EXIT_CFN_FAILED
    fi
    
    # Parse outputs and store in global variables
    BUCKET_NAME=$(echo "$outputs" | jq -r '.[] | select(.OutputKey=="BucketName") | .OutputValue')
    DISTRIBUTION_ID=$(echo "$outputs" | jq -r '.[] | select(.OutputKey=="DistributionId") | .OutputValue')
    DISTRIBUTION_DOMAIN=$(echo "$outputs" | jq -r '.[] | select(.OutputKey=="DistributionDomainName") | .OutputValue')
    REGISTRY_URL=$(echo "$outputs" | jq -r '.[] | select(.OutputKey=="MCPRegistryURL") | .OutputValue')
    
    # Verify required outputs were retrieved
    if [[ -z "$BUCKET_NAME" || "$BUCKET_NAME" == "null" ]]; then
        error "Failed to retrieve BucketName from stack outputs"
        exit $EXIT_CFN_FAILED
    fi
    
    if [[ -z "$DISTRIBUTION_ID" || "$DISTRIBUTION_ID" == "null" ]]; then
        error "Failed to retrieve DistributionId from stack outputs"
        exit $EXIT_CFN_FAILED
    fi
    
    if [[ -z "$DISTRIBUTION_DOMAIN" || "$DISTRIBUTION_DOMAIN" == "null" ]]; then
        error "Failed to retrieve DistributionDomainName from stack outputs"
        exit $EXIT_CFN_FAILED
    fi
    
    if [[ -z "$REGISTRY_URL" || "$REGISTRY_URL" == "null" ]]; then
        error "Failed to retrieve MCPRegistryURL from stack outputs"
        exit $EXIT_CFN_FAILED
    fi
    
    info "Stack outputs retrieved:"
    info "  Bucket Name:       $BUCKET_NAME"
    info "  Distribution ID:   $DISTRIBUTION_ID"
    info "  Distribution Domain: $DISTRIBUTION_DOMAIN"
    info "  Registry URL:      $REGISTRY_URL"

    # Retrieve signed URL from Secrets Manager if in signed mode
    if [[ "$MODE" == "signed" ]]; then
        local signed_url_secret_arn
        signed_url_secret_arn=$(echo "$outputs" | jq -r '.[] | select(.OutputKey=="SignedRegistryURL") | .OutputValue')
        if [[ -z "$signed_url_secret_arn" || "$signed_url_secret_arn" == "null" ]]; then
            error "Failed to retrieve SignedRegistryURL secret ARN from stack outputs. The custom resource may have failed."
            exit $EXIT_CFN_FAILED
        fi
        info "  Signed URL Secret ARN: $signed_url_secret_arn"
        info "Retrieving signed URL from Secrets Manager..."
        SIGNED_REGISTRY_URL=$(aws secretsmanager get-secret-value \
            --secret-id "$signed_url_secret_arn" \
            --region "$REGION" \
            --query 'SecretString' \
            --output text 2>&1)
        if [[ $? -ne 0 || -z "$SIGNED_REGISTRY_URL" ]]; then
            error "Failed to retrieve signed URL from Secrets Manager"
            exit $EXIT_CFN_FAILED
        fi
        info "  Signed Registry URL: (retrieved, will display below)"
    fi
}

#######################################
# Upload registry file to S3
# Globals:
#   REGISTRY_FILE
#   REGION
# Arguments:
#   $1 - S3 bucket name
# Returns:
#   0 on success, exits with EXIT_S3_FAILED on failure
#######################################
upload_registry() {
    local bucket_name="$1"
    
    info "Uploading registry file to S3 bucket: $bucket_name"
    
    # Upload registry file with content-type application/json (Requirement 2.2)
    # The aws s3 cp command is idempotent - it will overwrite existing files (Requirement 2.5)
    if ! aws s3 cp "$REGISTRY_FILE" "s3://${bucket_name}/mcp-registry.json" \
        --content-type "application/json" \
        --region "$REGION"; then
        error "Failed to upload registry file to S3"
        exit $EXIT_S3_FAILED
    fi
    
    info "Registry file uploaded successfully to s3://${bucket_name}/mcp-registry.json"
}

#######################################
# Create CloudFront cache invalidation
# Globals:
#   None
# Arguments:
#   $1 - CloudFront distribution ID
# Returns:
#   0 on success, exits with EXIT_INVALIDATION_FAILED on failure
#######################################
invalidate_cache() {
    local distribution_id="$1"
    
    info "Creating CloudFront cache invalidation for distribution: $distribution_id"
    
    # Create invalidation for /mcp-registry.json path (Requirement 2.3)
    # CloudFront is a global service, so no region parameter is needed
    # The invalidation is created asynchronously - we don't wait for completion
    local invalidation_output
    if ! invalidation_output=$(aws cloudfront create-invalidation \
        --distribution-id "$distribution_id" \
        --paths "/mcp-registry.json" \
        --output json 2>&1); then
        error "Failed to create CloudFront cache invalidation: $invalidation_output"
        exit $EXIT_INVALIDATION_FAILED
    fi
    
    # Extract invalidation ID from the response
    local invalidation_id
    invalidation_id=$(echo "$invalidation_output" | jq -r '.Invalidation.Id')
    
    if [[ -z "$invalidation_id" || "$invalidation_id" == "null" ]]; then
        error "Failed to retrieve invalidation ID from response"
        exit $EXIT_INVALIDATION_FAILED
    fi
    
    info "CloudFront cache invalidation created successfully"
    info "  Invalidation ID: $invalidation_id"
    info "  Path: /mcp-registry.json"
    info "  Note: Invalidation is processing asynchronously"
}

#######################################
# Display deployment success output
# Globals:
#   MODE
#   SIGNED_REGISTRY_URL
# Arguments:
#   $1 - CloudFront domain name
#   $2 - MCP Registry URL
# Returns:
#   None
#######################################
display_success() {
    local cloudfront_domain="$1"
    local registry_url="$2"
    
    echo ""
    echo "╔══════════════════════════════════════════════════════════════════════════════╗"
    echo "║                                                                              ║"
    echo "║                    🎉 MCP REGISTRY DEPLOYMENT SUCCESSFUL 🎉                  ║"
    echo "║                                                                              ║"
    echo "╠══════════════════════════════════════════════════════════════════════════════╣"
    echo "║                                                                              ║"
    echo "║  CloudFront Distribution Domain:                                             ║"
    printf "║    %-72s ║\n" "$cloudfront_domain"
    echo "║                                                                              ║"
    echo "║  MCP Registry URL:                                                           ║"
    printf "║    %-72s ║\n" "$registry_url"
    echo "║                                                                              ║"

    # Display signed URL info if in signed mode
    if [[ "$MODE" == "signed" && -n "$SIGNED_REGISTRY_URL" ]]; then
        echo "╠══════════════════════════════════════════════════════════════════════════════╣"
        echo "║                                                                              ║"
        echo "║  ⚠️  SIGNED URL (TREAT AS SECRET CREDENTIAL):                                ║"
        printf "║    %-72s ║\n" "$SIGNED_REGISTRY_URL"
        echo "║                                                                              ║"
        echo "║  ⚠️  WARNING: This URL contains embedded authentication credentials.          ║"
        echo "║  Do NOT share it publicly. Treat it like a password.                         ║"
        echo "║  To revoke access, redeploy with --mode public or delete the stack.          ║"
        echo "║                                                                              ║"
    fi

    echo "╠══════════════════════════════════════════════════════════════════════════════╣"
    echo "║                                                                              ║"
    echo "║  Next Steps:                                                                 ║"
    if [[ "$MODE" == "signed" && -n "$SIGNED_REGISTRY_URL" ]]; then
        echo "║    1. Configure your Kiro client to use the Signed URL above               ║"
    else
        echo "║    1. Configure your Kiro client to use the MCP Registry URL above          ║"
    fi
    echo "║    2. The registry file is now accessible via CloudFront CDN                ║"
    echo "║    3. Cache invalidation has been triggered (may take a few minutes)        ║"
    echo "║                                                                              ║"
    echo "╚══════════════════════════════════════════════════════════════════════════════╝"
    echo ""
}

#######################################
# Delete CloudFormation stack and all resources
# Globals:
#   STACK_NAME
#   REGION
# Arguments:
#   None
# Returns:
#   0 on success, exits with EXIT_DELETE_FAILED on failure
#######################################
delete_stack() {
    info "Deleting stack: $STACK_NAME"
    
    # First, check if the stack exists
    if ! aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" &>/dev/null; then
        error "Stack '$STACK_NAME' does not exist in region '$REGION'"
        exit $EXIT_DELETE_FAILED
    fi
    
    # Get the bucket name from stack outputs before deletion
    local bucket_name
    bucket_name=$(aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --query 'Stacks[0].Outputs[?OutputKey==`BucketName`].OutputValue' \
        --output text 2>/dev/null)
    
    # Empty the S3 bucket if it exists (CloudFormation can't delete non-empty buckets)
    if [[ -n "$bucket_name" && "$bucket_name" != "None" ]]; then
        echo ""
        warn "This will permanently delete all contents of S3 bucket: $bucket_name"
        read -r -p "Are you sure you want to proceed? (y/N): " confirm
        if [[ "$confirm" != "y" && "$confirm" != "Y" ]]; then
            info "Aborted by user"
            exit $EXIT_SUCCESS
        fi
        info "Emptying S3 bucket: $bucket_name"
        if ! aws s3 rm "s3://${bucket_name}" --recursive --region "$REGION" 2>/dev/null; then
            warn "Could not empty bucket (may already be empty or deleted)"
        fi
    fi
    
    # Delete the CloudFormation stack
    info "Deleting CloudFormation stack..."
    if ! aws cloudformation delete-stack \
        --stack-name "$STACK_NAME" \
        --region "$REGION"; then
        error "Failed to initiate stack deletion"
        exit $EXIT_DELETE_FAILED
    fi
    
    # Wait for stack deletion to complete
    info "Waiting for stack deletion to complete (this may take a few minutes)..."
    if ! aws cloudformation wait stack-delete-complete \
        --stack-name "$STACK_NAME" \
        --region "$REGION"; then
        error "Stack deletion failed or timed out"
        error "Check the AWS Console for more details"
        exit $EXIT_DELETE_FAILED
    fi
    
    echo ""
    echo "╔══════════════════════════════════════════════════════════════════════════════╗"
    echo "║                                                                              ║"
    echo "║                    🗑️  MCP REGISTRY STACK DELETED 🗑️                         ║"
    echo "║                                                                              ║"
    echo "╠══════════════════════════════════════════════════════════════════════════════╣"
    echo "║                                                                              ║"
    printf "║  Stack Name: %-63s ║\n" "$STACK_NAME"
    printf "║  Region:     %-63s ║\n" "$REGION"
    echo "║                                                                              ║"
    echo "║  All resources have been removed:                                            ║"
    echo "║    • S3 bucket and contents                                                  ║"
    echo "║    • CloudFront distribution                                                 ║"
    echo "║    • WAF resources (if deployed in restricted mode)                          ║"
    echo "║                                                                              ║"
    echo "╚══════════════════════════════════════════════════════════════════════════════╝"
    echo ""
}

#######################################
# Main function
# Globals:
#   All script globals
# Arguments:
#   $@ - Command-line arguments
# Returns:
#   Exit code based on success/failure
#######################################
main() {
    # Parse command-line arguments
    parse_arguments "$@"

    # Validate parameters
    validate_parameters

    # Handle delete mode
    if [[ "$DELETE_MODE" == true ]]; then
        delete_stack
        exit $EXIT_SUCCESS
    fi

    # Deploy CloudFormation stack
    deploy_stack

    # Validate registry file (unless skipped)
    if [[ "$SKIP_VALIDATION" != true ]]; then
        validate_registry
    fi

    # Upload registry file to S3
    upload_registry "$BUCKET_NAME"

    # Create CloudFront cache invalidation
    invalidate_cache "$DISTRIBUTION_ID"

    # Display success output (Requirement 2.10)
    display_success "$DISTRIBUTION_DOMAIN" "$REGISTRY_URL"

    # Exit with success code
    exit $EXIT_SUCCESS
}

# Run main function with all arguments
main "$@"
