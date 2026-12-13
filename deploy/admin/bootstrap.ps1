# EADL administrator bootstrap for the Gmail Cleaner API.
# Run this only in an EADL-controlled project after `gcloud auth login`.
# This script never creates or downloads a service-account JSON key.

$ErrorActionPreference = "Stop"

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) {
    Write-Error "gcloud is not installed. Install the Google Cloud SDK, sign in as an EADL administrator, and run this script again. Customers do not run this."
}

$Project = $env:EADL_GCP_PROJECT
$Region = if ($env:EADL_GCP_REGION) { $env:EADL_GCP_REGION } else { "asia-south1" }
$Bucket = $env:EADL_GCS_BUCKET
if (-not $Project -or -not $Bucket) {
    Write-Error "Set EADL_GCP_PROJECT and EADL_GCS_BUCKET. Do not put a service-account key in the environment."
}

gcloud config set project $Project
gcloud services enable gmail.googleapis.com drive.googleapis.com storage.googleapis.com run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com

gcloud storage buckets create "gs://$Bucket" --location=$Region --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$Bucket" --update-labels=product=eadl-gmail-cleaner

$Account = "eadl-gmail-cleaner@$Project.iam.gserviceaccount.com"
gcloud iam service-accounts create eadl-gmail-cleaner --display-name="EADL Gmail Cleaner runtime"
gcloud storage buckets add-iam-policy-binding "gs://$Bucket" --member="serviceAccount:$Account" --role="roles/storage.objectAdmin"

Write-Host ""
Write-Host "Runtime identity: $Account"
Write-Host "No JSON key was created. Deploy the API with this identity attached."
Write-Host "Store these Secret Manager names for Cloud Run: eadl-jwt-secret, eadl-oauth-client-secret, eadl-webhook-secret, eadl-database-url."
Write-Host "Jenkins deploys only when EADL_GCP_PROJECT and EADL_GCS_BUCKET are set on the agent. It does not read a JSON key."
Write-Host "Publish price_catalog.example.json only after filling current GCP prices."
