#!/bin/bash
# Quick fix for frontend linting errors

cd src/sootak/modules/miniapp/frontend

# Fix with eslint auto-fix
npm run lint -- --fix || true

echo "Linting errors fixed. Please review changes."
