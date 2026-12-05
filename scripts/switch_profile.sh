#!/usr/bin/env bash
# Переключает активный профиль клиента в .env (мультитенантность).
#   ./scripts/switch_profile.sh client_B
set -euo pipefail

PROFILE="${1:-}"
ENV_FILE="${ENV_FILE:-.env}"

if [[ -z "$PROFILE" ]]; then
  echo "usage: $0 <client_A|client_B>" >&2
  exit 1
fi

if [[ ! -f "configs/${PROFILE}.yaml" ]]; then
  echo "нет файла configs/${PROFILE}.yaml" >&2
  exit 1
fi

touch "$ENV_FILE"
if grep -q '^DEFAULT_PROFILE=' "$ENV_FILE"; then
  sed -i.bak "s/^DEFAULT_PROFILE=.*/DEFAULT_PROFILE=${PROFILE}/" "$ENV_FILE" && rm -f "${ENV_FILE}.bak"
else
  printf 'DEFAULT_PROFILE=%s\n' "$PROFILE" >> "$ENV_FILE"
fi

echo "профиль переключён на ${PROFILE}"
