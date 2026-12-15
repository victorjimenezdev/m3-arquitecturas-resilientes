#!/usr/bin/env bash
set -euo pipefail

# Build a fresh archive containing only the four Lambda modules.
cd "$(dirname "$0")/.."
mkdir -p dist
work="$(mktemp -d dist/lambda.XXXXXXXX)"
trap 'rm -f "$work/lambda.zip"; rmdir "$work"' EXIT
zip -q -X -j "$work/lambda.zip" src/aws.mjs src/gateway.mjs src/health.mjs src/services.mjs
unzip -tq "$work/lambda.zip"
mv "$work/lambda.zip" dist/m3-lambda.zip
printf '%s\n' 'Created dist/m3-lambda.zip'
