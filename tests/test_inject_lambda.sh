#!/bin/bash
# Test that inject_lambda_code produces valid YAML with the Lambda code injected.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/mcp-registry-infrastructure.yaml"
LAMBDA_SOURCE="${SCRIPT_DIR}/lambda_handler/index.py"

echo "=== Test: inject_lambda_code simulation ==="

# Simulate the injection logic from deploy.sh (python3 approach)
prepared=$(mktemp /tmp/test-inject-XXXXXXXXXX)
mv "$prepared" "${prepared}.yaml"
prepared="${prepared}.yaml"
trap "rm -f '$prepared'" EXIT

python3 - "$TEMPLATE" "$LAMBDA_SOURCE" "$prepared" << 'INJECT_EOF'
import sys, re

template_path, lambda_path, output_path = sys.argv[1], sys.argv[2], sys.argv[3]

with open(lambda_path, 'r') as f:
    code = f.read()

code = code.replace('from lambda_handler import cfnresponse', 'import cfnresponse')
code = re.sub(r'  # nosec B\d+ - .*$', '', code, flags=re.MULTILINE)

indented_lines = []
for line in code.splitlines():
    if line.strip():
        indented_lines.append('          ' + line)
    else:
        indented_lines.append('')
indented_code = '\n'.join(indented_lines)

with open(template_path, 'r') as f:
    template = f.read()

template = template.replace(
    'ZipFile: "__LAMBDA_CODE_PLACEHOLDER__"',
    'ZipFile: |\n' + indented_code
)

with open(output_path, 'w') as f:
    f.write(template)
INJECT_EOF

# Check 1: Placeholder should be gone
if grep -q "__LAMBDA_CODE_PLACEHOLDER__" "$prepared"; then
    echo "FAIL: Placeholder still present in output"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: Placeholder replaced"

# Check 2: Lambda code should be present
if ! grep -q "def handler(event, context):" "$prepared"; then
    echo "FAIL: handler function not found in output"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: handler function found"

# Check 3: Local import should be rewritten
if grep -q "from lambda_handler import cfnresponse" "$prepared"; then
    echo "FAIL: Local import not rewritten"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: Local import rewritten"

# Check 4: Lambda runtime import should be present
if ! grep -q "import cfnresponse" "$prepared"; then
    echo "FAIL: 'import cfnresponse' not found"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: 'import cfnresponse' present"

# Check 5: ZipFile: | should be present
if ! grep -q 'ZipFile: |' "$prepared"; then
    echo "FAIL: 'ZipFile: |' not found"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: ZipFile block header correct"

# Check 6: No deprecated utcnow
if grep -q "datetime.datetime.utcnow()" "$prepared"; then
    echo "FAIL: deprecated utcnow() found"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: No deprecated utcnow()"

# Check 7: nosec comments stripped
if grep -q "# nosec B" "$prepared"; then
    echo "FAIL: nosec comments not stripped"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: nosec comments stripped"

# Check 8: No unused base64 import
if grep -q "import base64" "$prepared"; then
    echo "FAIL: unused base64 import found"
    rm -f "$prepared"
    exit 1
fi
echo "PASS: No unused base64 import"

rm -f "$prepared"
echo ""
echo "=== All injection tests passed ==="
