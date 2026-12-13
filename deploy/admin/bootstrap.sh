#!/usr/bin/env bash
# EADL administrator bootstrap. Never creates a downloadable service-account key.
set -euo pipefail

if ! command -v gcloud >/dev/null 2>&1; then
  echo "gcloud is not installed. An EADL administrator must install it and sign in. Customers do not run this." >&2
  exit 1
fi

if [[ -z "${EADL_GCP_PROJECT:-}" || -z "${EADL_GCS_BUCKET:-}" ]]; then
  echo "Set EADL_GCP_PROJECT and EADL_GCS_BUCKET." >&2
  exit 1
fi

REGION="${EADL_GCP_REGION:-asia-south1}"
gcloud config set project "$EADL_GCP_PROJECT"
gcloud services enable gmail.googleapis.com drive.googleapis.com storage.googleapis.com run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com
gcloud storage buckets create "gs://${EADL_GCS_BUCKET}" --location="$REGION" --uniform-bucket-level-access --public-access-prevention
ACCOUNT="eadl-gmail-cleaner@${EADL_GCP_PROJECT}.iam.gserviceaccount.com"
gcloud iam service-accounts create eadl-gmail-cleaner --display-name="EADL Gmail Cleaner runtime"
gcloud storage buckets add-iam-policy-binding "gs://${EADL_GCS_BUCKET}" --member="serviceAccount:${ACCOUNT}" --role="roles/storage.objectAdmin"
echo "Runtime identity: ${ACCOUNT}"
echo "No JSON key was created."
echo "Store Secret Manager names eadl-jwt-secret, eadl-oauth-client-secret, eadl-webhook-secret, and eadl-database-url."
echo "Jenkins deploys only when EADL_GCP_PROJECT and EADL_GCS_BUCKET are set on the agent."
