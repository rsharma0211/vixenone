#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"
CLOUD_TOOLS="${REPO_ROOT}/scripts/cloud-tools.sh"

DRY_RUN="${DRY_RUN:-0}"
COMMAND=""
TMP_FILE=""

cleanup_tmp() {
  if [ -n "${TMP_FILE:-}" ]; then
    rm -f "${TMP_FILE}"
  fi
}

trap cleanup_tmp EXIT INT TERM

for arg in "$@"; do
  case "$arg" in
    --dry-run)
      DRY_RUN=1
      ;;
    *)
      if [ -z "$COMMAND" ]; then
        COMMAND="$arg"
      else
        echo "Error: Unexpected argument '$arg'" >&2
        exit 1
      fi
      ;;
  esac
done

if [ -z "$COMMAND" ]; then
  echo "Usage: $0 [--dry-run] <export-leads|export-accounts|change-plan|resend-notifications|set-admin>" >&2
  exit 1
fi

load_config() {
  if [ ! -f "$ENV_FILE" ]; then
    echo "Error: Root .env file not found at ${ENV_FILE}" >&2
    exit 1
  fi

  while IFS='=' read -r key val || [ -n "$key" ]; do
    key=$(echo "$key" | tr -d '\r' | xargs 2>/dev/null || echo "$key" | tr -d '\r')
    [[ "$key" =~ ^#.* ]] && continue
    [ -z "$key" ] && continue
    if [[ "$key" == PROD_* ]]; then
      if [ -z "${!key+x}" ]; then
        val=$(echo "$val" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")
        export "$key=$val"
      fi
    fi
  done < "$ENV_FILE"

  local missing=()
  for var in PROD_PROJECT_ID PROD_REGION PROD_BUCKET; do
    if [ -z "${!var:-}" ]; then
      missing+=("$var")
    fi
  done

  if [ ${#missing[@]} -gt 0 ]; then
    echo "Error: Missing required production configuration variables in .env:" >&2
    for m in "${missing[@]}"; do
      echo "  - $m" >&2
    done
    exit 1
  fi
}

run_cloud_cmd() {
  if [ "$DRY_RUN" = "1" ]; then
    echo "[dry-run] ${CLOUD_TOOLS} $*"
  else
    echo "==> Running: ${CLOUD_TOOLS} $*"
    "${CLOUD_TOOLS}" "$@"
  fi
}

list_bucket_prefix() {
  local prefix_url="$1"
  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud storage ls "${prefix_url}"
    return 0
  fi

  local out rc=0
  out=$("${CLOUD_TOOLS}" gcloud storage ls "${prefix_url}" 2>&1) || rc=$?
  if [ "$rc" -ne 0 ]; then
    if printf '%s\n' "$out" | grep -qiE "matched no objects|not found|404"; then
      return 0
    fi
    echo "Error: Bucket listing failed for ${prefix_url}:" >&2
    echo "$out" >&2
    return 1
  fi
  printf '%s\n' "$out" | grep -E '^gs://' || true
}

report_download_failure() {
  local reason="$1"
  local bucket_obj="$2"
  local rel_dest="$3"
  {
    echo "Error: ${reason}"
    echo "Bucket object kept at: ${bucket_obj}"
    echo "Run these from the repo root."
    echo "  ./scripts/cloud-tools.sh gcloud storage cp \"${bucket_obj}\" \"${rel_dest}\""
    echo "  ./scripts/cloud-tools.sh gcloud storage rm \"${bucket_obj}\""
  } >&2
}

download_new_object() {
  local prefix="$1"
  local local_name="$2"
  local before_list="$3"
  local after_list="$4"
  local exports_dir="${REPO_ROOT}/exports"
  local rel_final_path="exports/${local_name}"
  local rel_tmp_path="exports/.${local_name}.$$.tmp"
  local final_path="${REPO_ROOT}/${rel_final_path}"

  if [ "$DRY_RUN" = "1" ]; then
    echo "[dry-run] mkdir -p exports"
    run_cloud_cmd gcloud storage cp "gs://${PROD_BUCKET}/ops-exports/${prefix}/<new-object>" "${rel_tmp_path}"
    echo "[dry-run] mv ${rel_tmp_path} ${rel_final_path}"
    run_cloud_cmd gcloud storage rm "gs://${PROD_BUCKET}/ops-exports/${prefix}/<new-object>"
    return 0
  fi

  local -a new_objs=()
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    if ! printf '%s\n' "$before_list" | grep -Fxq "$line"; then
      new_objs+=("$line")
    fi
  done <<< "$after_list"

  local folder_path="gs://${PROD_BUCKET}/ops-exports/${prefix}/"
  if [ "${#new_objs[@]}" -eq 0 ]; then
    echo "Error: No new object found under ${folder_path}" >&2
    exit 1
  fi
  if [ "${#new_objs[@]}" -gt 1 ]; then
    echo "Error: Expected 1 new object under ${folder_path}, found ${#new_objs[@]}." >&2
    exit 1
  fi

  local new_obj="${new_objs[0]}"

  mkdir -p "${exports_dir}"
  TMP_FILE="${REPO_ROOT}/${rel_tmp_path}"
  if ! "${CLOUD_TOOLS}" gcloud storage cp "${new_obj}" "${rel_tmp_path}"; then
    rm -f "${TMP_FILE}"
    TMP_FILE=""
    report_download_failure "Failed to download ${new_obj}" "${new_obj}" "${rel_final_path}"
    exit 1
  fi

  if [ ! -s "${TMP_FILE}" ]; then
    rm -f "${TMP_FILE}"
    TMP_FILE=""
    report_download_failure "Download command succeeded, but file is missing or empty at ${rel_tmp_path}" "${new_obj}" "${rel_final_path}"
    exit 1
  fi

  if ! mv "${TMP_FILE}" "${final_path}"; then
    rm -f "${TMP_FILE}"
    TMP_FILE=""
    report_download_failure "Failed to move ${rel_tmp_path} to ${rel_final_path}" "${new_obj}" "${rel_final_path}"
    exit 1
  fi
  TMP_FILE=""
  echo "Downloaded ${new_obj} -> ${rel_final_path}"

  if ! "${CLOUD_TOOLS}" gcloud storage rm "${new_obj}"; then
    {
      echo "Error: Failed to delete ${new_obj}. Local file kept at ${rel_final_path}."
      echo "Bucket object kept at: ${new_obj}"
      echo "Run these from the repo root."
      echo "  ./scripts/cloud-tools.sh gcloud storage rm \"${new_obj}\""
    } >&2
    exit 1
  fi
}

step_export() {
  local prefix="$1"
  local ext="$2"
  load_config
  check_prepare_max_retries

  local prefix_url="gs://${PROD_BUCKET}/ops-exports/${prefix}/"
  local stamp
  stamp=$(date +%Y%m%d-%H%M%S)
  local local_name="${prefix}-${stamp}.${ext}"

  local before_list=""
  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud storage ls "${prefix_url}"
  else
    before_list=$(list_bucket_prefix "${prefix_url}")
  fi

  run_cloud_cmd gcloud run jobs execute vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --args="ops,${prefix},--to-bucket" \
    --wait

  local after_list=""
  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud storage ls "${prefix_url}"
  else
    after_list=$(list_bucket_prefix "${prefix_url}")
  fi

  download_new_object "${prefix}" "${local_name}" "${before_list}" "${after_list}"
}

validate_change_plan_inputs() {
  local account_id="${ACCOUNT_ID:-}"
  local action="${ACTION:-}"
  local limit="${LIMIT:-}"
  local days="${DAYS:-}"

  local uuid_re='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
  if [ -z "$account_id" ] || ! [[ "$account_id" =~ $uuid_re ]]; then
    echo "Error: ACCOUNT_ID must be a valid UUID (got '${account_id}')." >&2
    exit 1
  fi

  case "$action" in
    mark-paid|extend-trial|end-paid|mark-internal)
      ;;
    *)
      echo "Error: ACTION must be one of mark-paid, extend-trial, end-paid, mark-internal (got '${action}')." >&2
      exit 1
      ;;
  esac

  if [ "$action" = "mark-internal" ] && { [ -n "$limit" ] || [ -n "$days" ]; }; then
    echo "Error: LIMIT and DAYS are not allowed for ACTION=mark-internal." >&2
    exit 1
  fi

  if [ -n "$limit" ] && ! [[ "$limit" =~ ^[0-9]+$ ]]; then
    echo "Error: LIMIT must be a whole number (got '${limit}')." >&2
    exit 1
  fi

  if [ -n "$days" ] && ! [[ "$days" =~ ^[0-9]+$ ]]; then
    echo "Error: DAYS must be a whole number (got '${days}')." >&2
    exit 1
  fi
}

check_prepare_max_retries() {
  echo "Checking vixenone-prepare maxRetries..."
  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud run jobs describe vixenone-prepare \
      --project "${PROD_PROJECT_ID}" \
      --region "${PROD_REGION}" \
      --format="value(spec.template.spec.template.spec.containers[0].image)"
    run_cloud_cmd gcloud run jobs describe vixenone-prepare \
      --project "${PROD_PROJECT_ID}" \
      --region "${PROD_REGION}" \
      --format="value(spec.template.spec.template.spec.maxRetries)"
    return 0
  fi

  local image=""
  if ! image=$("${CLOUD_TOOLS}" gcloud run jobs describe vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --format="value(spec.template.spec.template.spec.containers[0].image)"); then
    echo "Error: Failed to describe vixenone-prepare job. Refusing to run ${COMMAND}." >&2
    exit 1
  fi
  image=$(printf '%s' "$image" | tr -d '\r\n[:space:]')
  if [ -z "$image" ]; then
    echo "Error: vixenone-prepare job image not found (job missing or unexpected format). Refusing to run ${COMMAND}." >&2
    exit 1
  fi

  local max_retries=""
  if ! max_retries=$("${CLOUD_TOOLS}" gcloud run jobs describe vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --format="value(spec.template.spec.template.spec.maxRetries)"); then
    echo "Error: Failed to describe vixenone-prepare job. Refusing to run ${COMMAND}." >&2
    exit 1
  fi
  max_retries=$(printf '%s' "$max_retries" | tr -d '\r\n[:space:]')
  if [ -z "$max_retries" ]; then
    max_retries="0"
  fi
  if [ "$max_retries" != "0" ]; then
    echo "Error: vixenone-prepare maxRetries is '${max_retries}' (must be 0). Refusing to run ${COMMAND}." >&2
    exit 1
  fi
}

wait_for_exit_code_3() {
  local exec_name="$1"
  local deadline=$((SECONDS + 60))

  while [ "$SECONDS" -lt "$deadline" ]; do
    if [ -n "$exec_name" ]; then
      local cond_out
      cond_out=$("${CLOUD_TOOLS}" gcloud run jobs executions describe "${exec_name}" \
        --project "${PROD_PROJECT_ID}" \
        --region "${PROD_REGION}" \
        --format="value(status.conditions[].message)" 2>/dev/null || true)
      if printf '%s\n' "$cond_out" | grep -qiE "exit\(3\)|exit code 3"; then
        return 0
      fi

      local log_out
      log_out=$("${CLOUD_TOOLS}" gcloud logging read \
        "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"${exec_name}\"" \
        --project "${PROD_PROJECT_ID}" \
        --limit=20 \
        --format="value(textPayload)" 2>/dev/null || true)
      if printf '%s\n' "$log_out" | grep -q "Report upload failed"; then
        return 0
      fi
    fi
    sleep 5
  done

  return 1
}

step_change_plan() {
  validate_change_plan_inputs
  load_config
  check_prepare_max_retries

  local prefix="change-plan"
  local prefix_url="gs://${PROD_BUCKET}/ops-exports/${prefix}/"
  local stamp
  stamp=$(date +%Y%m%d-%H%M%S)
  local local_name="${prefix}-${stamp}.txt"

  local before_list=""
  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud storage ls "${prefix_url}"
  else
    before_list=$(list_bucket_prefix "${prefix_url}")
  fi

  local args="ops,change-plan,--account-id,${ACCOUNT_ID},--action,${ACTION}"
  if [ "${ACTION}" != "mark-internal" ]; then
    if [ -n "${LIMIT:-}" ]; then
      args="${args},--limit,${LIMIT}"
    fi
    if [ -n "${DAYS:-}" ]; then
      args="${args},--days,${DAYS}"
    fi
  fi
  if [ "${APPLY:-0}" = "1" ]; then
    args="${args},--apply"
  fi
  args="${args},--to-bucket"

  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud run jobs execute vixenone-prepare \
      --project "${PROD_PROJECT_ID}" \
      --region "${PROD_REGION}" \
      --args="${args}" \
      --wait
    run_cloud_cmd gcloud storage ls "${prefix_url}"
    download_new_object "${prefix}" "${local_name}" "" ""
    return 0
  fi

  local exec_out rc=0
  exec_out=$("${CLOUD_TOOLS}" gcloud run jobs execute vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --args="${args}" \
    --wait 2>&1) || rc=$?

  if [ "$rc" -ne 0 ]; then
    echo "$exec_out" >&2
    local exec_name
    exec_name=$(printf '%s\n' "$exec_out" | grep -oE 'vixenone-prepare-[a-z0-9]+' | head -n 1 || true)

    if [ -n "$exec_name" ] && wait_for_exit_code_3 "$exec_name"; then
      if [ "${APPLY:-0}" = "1" ]; then
        echo "Report upload failed (exit code 3). The change is applied. Do not run it again." >&2
      else
        echo "Report upload failed (exit code 3). Dry run, nothing changed." >&2
      fi
      exit 3
    fi

    if [ "${APPLY:-0}" = "1" ]; then
      echo "The change may be applied. Check the accounts export before you run it again." >&2
    else
      echo "The job failed. No change was applied." >&2
    fi
    exit 1
  fi

  local after_list
  after_list=$(list_bucket_prefix "${prefix_url}")
  download_new_object "${prefix}" "${local_name}" "${before_list}" "${after_list}"
}

step_resend_notifications() {
  load_config
  check_prepare_max_retries

  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud run jobs execute vixenone-prepare \
      --project "${PROD_PROJECT_ID}" \
      --region "${PROD_REGION}" \
      --args="ops,resend-notifications" \
      --wait
    run_cloud_cmd gcloud logging read \
      "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"<execution-name>\"" \
      --project "${PROD_PROJECT_ID}" \
      --limit=20 \
      --format="value(textPayload)"
    return 0
  fi

  local exec_out rc=0
  exec_out=$("${CLOUD_TOOLS}" gcloud run jobs execute vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --args="ops,resend-notifications" \
    --wait 2>&1) || rc=$?
  echo "$exec_out"
  if [ "$rc" -ne 0 ]; then
    echo "Error: resend-notifications job failed (exit code ${rc})." >&2
    exit "$rc"
  fi

  local exec_name
  exec_name=$(printf '%s\n' "$exec_out" | grep -oE 'vixenone-prepare-[a-z0-9]+' | head -n 1 || true)
  if [ -z "$exec_name" ]; then
    echo "Execution name not found. Check the job logs." >&2
    exit 1
  fi

  local deadline=$((SECONDS + 60))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if [ -n "$exec_name" ]; then
      local log_out
      log_out=$("${CLOUD_TOOLS}" gcloud logging read \
        "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"${exec_name}\"" \
        --project "${PROD_PROJECT_ID}" \
        --limit=20 \
        --format="value(textPayload)" 2>/dev/null || true)
      local counts_line
      counts_line=$(printf '%s\n' "$log_out" | grep "Resend failed notifications complete:" | head -n 1 || true)
      if [ -n "$counts_line" ]; then
        echo "$counts_line"
        return 0
      fi
    fi
    sleep 5
  done

  echo "Execution: ${exec_name:-unknown}"
  echo "Counts not found yet. Check the job logs."
  return 0
}

validate_set_admin_inputs() {
  local account_id="${ACCOUNT_ID:-}"
  local action="${ACTION:-}"

  local uuid_re='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
  if [ -z "$account_id" ] || ! [[ "$account_id" =~ $uuid_re ]]; then
    echo "Error: ACCOUNT_ID must be a valid UUID (got '${account_id}')." >&2
    exit 1
  fi

  case "$action" in
    grant|revoke)
      ;;
    *)
      echo "Error: ACTION must be grant or revoke (got '${action}')." >&2
      exit 1
      ;;
  esac
}

read_set_admin_log() {
  local exec_name="$1"
  local log_cmd="${CLOUD_TOOLS} gcloud logging read 'resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"${exec_name}\"' --project \"${PROD_PROJECT_ID}\" --limit=20 --format=\"value(textPayload)\""
  local try=1
  while [ "$try" -le 6 ]; do
    local log_out=""
    log_out=$("${CLOUD_TOOLS}" gcloud logging read \
      "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"${exec_name}\"" \
      --project "${PROD_PROJECT_ID}" \
      --limit=20 \
      --format="value(textPayload)" 2>/dev/null || true)
    local result_line=""
    result_line=$(printf '%s\n' "$log_out" | grep '^user_id=' | head -n 1 || true)
    if [ -n "$result_line" ]; then
      echo "$result_line"
      return 0
    fi
    if [ "$try" -lt 6 ]; then
      sleep 5
    fi
    try=$((try + 1))
  done

  echo "Execution: ${exec_name}"
  echo "Result line not found yet. Run this command to check the job logs:"
  echo "  ${log_cmd}"
  return 0
}

step_set_admin() {
  validate_set_admin_inputs
  load_config
  check_prepare_max_retries

  local action_flag="--revoke"
  if [ "${ACTION}" = "grant" ]; then
    action_flag="--grant"
  fi

  local args="ops,set-admin,--account-id,${ACCOUNT_ID},${action_flag}"
  if [ "${APPLY:-0}" = "1" ]; then
    args="${args},--apply"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    run_cloud_cmd gcloud run jobs execute vixenone-prepare \
      --project "${PROD_PROJECT_ID}" \
      --region "${PROD_REGION}" \
      --args="${args}" \
      --wait
    run_cloud_cmd gcloud logging read \
      "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"<execution-name>\"" \
      --project "${PROD_PROJECT_ID}" \
      --limit=20 \
      --format="value(textPayload)"
    return 0
  fi

  local exec_out rc=0
  exec_out=$("${CLOUD_TOOLS}" gcloud run jobs execute vixenone-prepare \
    --project "${PROD_PROJECT_ID}" \
    --region "${PROD_REGION}" \
    --args="${args}" \
    --wait 2>&1) || rc=$?
  echo "$exec_out"
  if [ "$rc" -ne 0 ]; then
    echo "Error: set-admin job failed (exit code ${rc})." >&2
    if [ "${APPLY:-0}" = "1" ]; then
      echo "APPLY=1 was set; the change may be applied. Check the job logs before you run it again." >&2
    else
      echo "APPLY=1 was not set; no change was applied." >&2
    fi
    local exec_name=""
    exec_name=$(printf '%s\n' "$exec_out" | grep -oE 'vixenone-prepare-[a-z0-9]+' | head -n 1 || true)
    if [ -n "$exec_name" ]; then
      read_set_admin_log "$exec_name"
    else
      echo "Execution name not found. Check the job logs." >&2
    fi
    exit "$rc"
  fi

  local exec_name=""
  exec_name=$(printf '%s\n' "$exec_out" | grep -oE 'vixenone-prepare-[a-z0-9]+' | head -n 1 || true)
  if [ -z "$exec_name" ]; then
    echo "Execution name not found. Check the job logs." >&2
    exit 1
  fi

  read_set_admin_log "$exec_name"
}

case "$COMMAND" in
  export-leads)
    step_export "export-leads" "csv"
    ;;
  export-accounts)
    step_export "export-accounts" "csv"
    ;;
  change-plan)
    step_change_plan
    ;;
  resend-notifications)
    step_resend_notifications
    ;;
  set-admin)
    step_set_admin
    ;;
  *)
    echo "Unknown command: $COMMAND" >&2
    exit 1
    ;;
esac
