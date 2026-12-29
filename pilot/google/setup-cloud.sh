#!/usr/bin/env bash
# Run in Google Cloud Shell with the company account. No billing link or private keys are created.
set -euo pipefail
umask 077
dir="$HOME/argus-pilot-cloud"
mkdir -p "$dir"
cd "$dir"
if [[ "${1:-}" == "--events-only" ]]; then
  if [[ $# -ne 3 || ! "$2" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ || ! "$3" =~ ^[0-9]+$ ]]; then
    echo 'Expected --events-only PROJECT_ID PROJECT_NUMBER' >&2
    exit 2
  fi
  project="$2"
  number=$(gcloud projects describe "$project" --format='value(projectNumber)')
  if [[ "$number" != "$3" ]]; then
    echo 'Project number mismatch. No changes made.' >&2
    exit 1
  fi
  export CLOUDSDK_CORE_PROJECT="$project"
  echo "Using existing project $project for notification delivery only."
else
  if [[ $# -gt 0 && ( $# -ne 1 || "$1" != "--snapshots-only" ) ]]; then
    echo 'Unknown arguments. No changes made.' >&2
    exit 2
  fi
  if [[ -s project-id ]]; then
    project=$(cat project-id)
  else
    project="argus-pilot-$(openssl rand -hex 5)"
    printf '%s\n' "$project" > project-id
  fi
  [[ "$project" =~ ^argus-pilot-[a-f0-9]{10}$ ]] || exit 1
  echo "Project $project for $(gcloud auth list --filter=status:ACTIVE --format='value(account)')"
  if ! gcloud projects describe "$project" >/dev/null 2>&1; then
    gcloud projects create "$project" --name="Argus pilot"
  fi
  export CLOUDSDK_CORE_PROJECT="$project"
  number=$(gcloud projects describe "$project" --format='value(projectNumber)')
  gcloud services enable drive.googleapis.com picker.googleapis.com apikeys.googleapis.com
  if ! gcloud services api-keys describe argus-picker --location=global >/dev/null 2>&1; then
    gcloud services api-keys create --key-id=argus-picker --display-name="Argus Picker" \
      --api-target=service=picker.googleapis.com --allowed-referrers="https://argus.nexityservices.com/*" >/dev/null
  fi
  key=$(gcloud services api-keys get-key-string argus-picker --location=global --format='value(keyString)')
  [[ -n "$key" && "$number" =~ ^[0-9]+$ ]] || exit 1
  printf 'ARGUS_GOOGLE_PROJECT_NUMBER=%s\nARGUS_GOOGLE_PICKER_KEY=%s\n' "$number" "$key" > picker.env
  echo "Picker prepared. Create a Web application in https://console.cloud.google.com/auth/clients?project=$project"
  echo "Origin https://argus.nexityservices.com"
  echo "Callback https://argus.nexityservices.com/app/protection/google/callback"
  echo "Keep picker.env private. Download it from $dir when finished."
  if [[ "$#" -eq 1 && "$1" == "--snapshots-only" ]]; then exit 0; fi

fi

# Dedicated topic. Only the Drive publisher should publish changes to it.
gcloud services enable workspaceevents.googleapis.com pubsub.googleapis.com iam.googleapis.com
topic=argus-permissions
sub=argus-delivery
account="argus-push@$project.iam.gserviceaccount.com"
endpoint="https://argus.nexityservices.com/api/pilot/google/events"
if ! gcloud iam service-accounts describe "$account" >/dev/null 2>&1; then
  gcloud iam service-accounts create argus-push --display-name="Argus Pub/Sub delivery"
fi
if ! gcloud pubsub topics describe "$topic" >/dev/null 2>&1; then
  gcloud pubsub topics create "$topic"
fi
gcloud pubsub topics add-iam-policy-binding "$topic" \
  --member=serviceAccount:drive-api-event-push@system.gserviceaccount.com \
  --role=roles/pubsub.publisher --quiet >/dev/null
gcloud beta services identity create --service=pubsub.googleapis.com --project="$project" --quiet >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$account" \
  --member="serviceAccount:service-$number@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountTokenCreator --quiet >/dev/null
if ! gcloud pubsub subscriptions describe "$sub" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$sub" --topic="$topic" --ack-deadline=60 \
    --push-endpoint="$endpoint" --push-auth-service-account="$account" \
    --push-auth-token-audience="$endpoint" --enable-message-ordering --expiration-period=never
fi
actual=$(gcloud pubsub subscriptions describe "$sub" --format='value(topic,pushConfig.pushEndpoint,pushConfig.oidcToken.serviceAccountEmail,pushConfig.oidcToken.audience)')
expected=$(printf 'projects/%s/topics/%s\t%s\t%s\t%s' "$project" "$topic" "$endpoint" "$account" "$endpoint")
if [[ "$actual" != "$expected" ]]; then
  echo 'Delivery settings do not match. Check the existing subscription before retrying.' >&2
  exit 1
fi
if [[ "${1:-}" == "--events-only" ]]; then
  echo "Argus notification channel ready for $project."
  exit 0
fi
printf 'ARGUS_GOOGLE_TOPIC=projects/%s/topics/%s\nARGUS_GOOGLE_PUSH_EMAIL=%s\nARGUS_GOOGLE_PUSH_SUBSCRIPTION=projects/%s/subscriptions/%s\n' \
  "$project" "$topic" "$account" "$project" "$sub" >> picker.env
echo "Notification channel prepared. Download $dir/picker.env privately."
