// Builds the API image and, on main, can deploy it to Cloud Run.
// The agent needs Python, Docker, and, for deploy only, gcloud already signed in.
// Do not store a service-account JSON key in this job or in the repository.

pipeline {
    agent any
    options {
        timestamps()
        disableConcurrentBuilds()
    }
    environment {
        IMAGE_NAME = 'eadl-gmail-cleaner-api'
    }
    stages {
        stage('Test') {
            steps {
                script {
                    if (isUnix()) {
                        sh 'python -m pip install -r requirements.txt && python -m pytest'
                    } else {
                        bat 'python -m pip install -r requirements.txt && python -m pytest'
                    }
                }
            }
        }
        stage('Docker image') {
            steps {
                script {
                    if (isUnix()) {
                        sh 'docker build -f deploy/docker/Dockerfile -t ${IMAGE_NAME}:ci .'
                    } else {
                        bat 'docker build -f deploy/docker/Dockerfile -t %IMAGE_NAME%:ci .'
                    }
                }
            }
        }
        stage('Deploy to Cloud Run') {
            when {
                allOf {
                    branch 'main'
                    expression { return env.EADL_GCP_PROJECT?.trim() && env.EADL_GCS_BUCKET?.trim() }
                }
            }
            steps {
                script {
                    if (isUnix()) {
                        sh '''
                            set -eu
                            REGION="${EADL_GCP_REGION:-asia-south1}"
                            REPO="${EADL_AR_REPO:-eadl-gmail-cleaner}"
                            IMAGE="${REGION}-docker.pkg.dev/${EADL_GCP_PROJECT}/${REPO}/api:${BUILD_NUMBER}"
                            gcloud artifacts repositories describe "$REPO" --project "$EADL_GCP_PROJECT" --location "$REGION" >/dev/null 2>&1 || \
                              gcloud artifacts repositories create "$REPO" --project "$EADL_GCP_PROJECT" --repository-format docker --location "$REGION"
                            gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet
                            docker tag eadl-gmail-cleaner-api:ci "$IMAGE"
                            docker push "$IMAGE"
                            gcloud run deploy eadl-gmail-cleaner-api \
                              --project "$EADL_GCP_PROJECT" \
                              --region "$REGION" \
                              --image "$IMAGE" \
                              --service-account "eadl-gmail-cleaner@${EADL_GCP_PROJECT}.iam.gserviceaccount.com" \
                              --allow-unauthenticated \
                              --set-env-vars "EADL_GCS_BUCKET=${EADL_GCS_BUCKET},EADL_OAUTH_CLIENT_ID=${EADL_OAUTH_CLIENT_ID:-}" \
                              --set-secrets "EADL_JWT_SECRET=eadl-jwt-secret:latest,EADL_OAUTH_CLIENT_SECRET=eadl-oauth-client-secret:latest,EADL_WEBHOOK_SECRET=eadl-webhook-secret:latest,EADL_DATABASE_URL=eadl-database-url:latest"
                        '''
                    } else {
                        bat '''
                            if "%EADL_GCP_REGION%"=="" set EADL_GCP_REGION=asia-south1
                            if "%EADL_AR_REPO%"=="" set EADL_AR_REPO=eadl-gmail-cleaner
                            set IMAGE=%EADL_GCP_REGION%-docker.pkg.dev/%EADL_GCP_PROJECT%/%EADL_AR_REPO%/api:%BUILD_NUMBER%
                            gcloud artifacts repositories describe %EADL_AR_REPO% --project %EADL_GCP_PROJECT% --location %EADL_GCP_REGION% || gcloud artifacts repositories create %EADL_AR_REPO% --project %EADL_GCP_PROJECT% --repository-format docker --location %EADL_GCP_REGION%
                            gcloud auth configure-docker %EADL_GCP_REGION%-docker.pkg.dev --quiet
                            docker tag eadl-gmail-cleaner-api:ci %IMAGE%
                            docker push %IMAGE%
                            gcloud run deploy eadl-gmail-cleaner-api --project %EADL_GCP_PROJECT% --region %EADL_GCP_REGION% --image %IMAGE% --service-account eadl-gmail-cleaner@%EADL_GCP_PROJECT%.iam.gserviceaccount.com --allow-unauthenticated --set-env-vars EADL_GCS_BUCKET=%EADL_GCS_BUCKET%,EADL_OAUTH_CLIENT_ID=%EADL_OAUTH_CLIENT_ID% --set-secrets EADL_JWT_SECRET=eadl-jwt-secret:latest,EADL_OAUTH_CLIENT_SECRET=eadl-oauth-client-secret:latest,EADL_WEBHOOK_SECRET=eadl-webhook-secret:latest,EADL_DATABASE_URL=eadl-database-url:latest
                        '''
                    }
                }
            }
        }
    }
}
