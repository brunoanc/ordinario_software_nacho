terraform {
  required_version = ">= 1.7.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  billing_project       = var.project_id
  user_project_override = true
}

resource "google_project_service" "nacho" {
  for_each = toset([
    "artifactregistry.googleapis.com",
    "firebase.googleapis.com",
    "firebaserules.googleapis.com",
    "firestore.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "identitytoolkit.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sts.googleapis.com",
  ])

  service            = each.key
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "nacho" {
  location      = var.region
  repository_id = "nacho"
  format        = "DOCKER"

  depends_on = [google_project_service.nacho["artifactregistry.googleapis.com"]]
}

resource "google_firestore_database" "nacho" {
  name                    = "(default)"
  location_id             = var.region
  type                    = "FIRESTORE_NATIVE"
  delete_protection_state = "DELETE_PROTECTION_ENABLED"
  deletion_policy         = "ABANDON"

  depends_on = [google_project_service.nacho["firestore.googleapis.com"]]
}

resource "google_firebaserules_ruleset" "nacho" {
  source {
    files {
      name    = "firestore.rules"
      content = file("${path.module}/../firestore.rules")
    }
  }

  depends_on = [google_project_service.nacho["firebaserules.googleapis.com"]]
}

resource "google_firebaserules_release" "nacho" {
  name         = "cloud.firestore"
  ruleset_name = "projects/${var.project_id}/rulesets/${google_firebaserules_ruleset.nacho.name}"

  depends_on = [google_firestore_database.nacho]
}

resource "google_service_account" "api" {
  account_id   = "nacho-api"
  display_name = "Nacho API"

  depends_on = [google_project_service.nacho["iam.googleapis.com"]]
}

resource "google_project_iam_custom_role" "auth_sessions" {
  role_id = "nachoAuthSessions"
  title   = "Nacho authentication sessions"
  permissions = [
    "firebaseauth.users.get",
    "firebaseauth.users.update",
  ]

  depends_on = [google_project_service.nacho["identitytoolkit.googleapis.com"]]
}

resource "google_project_iam_member" "firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = google_service_account.api.member
}

resource "google_project_iam_member" "auth_sessions" {
  project = var.project_id
  role    = google_project_iam_custom_role.auth_sessions.name
  member  = google_service_account.api.member
}

resource "google_secret_manager_secret" "firebase_api_key" {
  secret_id = "nacho-firebase-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.nacho["secretmanager.googleapis.com"]]
}

resource "google_secret_manager_secret_iam_member" "firebase_api_key" {
  secret_id = google_secret_manager_secret.firebase_api_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.api.member
}

locals {
  image_repository = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.nacho.repository_id}/api"
}

resource "google_cloud_run_v2_service" "nacho" {
  count = var.image_tag == null ? 0 : 1

  name                 = "nacho"
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_ALL"
  invoker_iam_disabled = true
  deletion_protection  = true

  scaling {
    max_instance_count = 2
  }

  template {
    service_account = google_service_account.api.email

    containers {
      image = "${local.image_repository}:${var.image_tag}"

      env {
        name  = "FIREBASE_PROJECT_ID"
        value = var.project_id
      }

      env {
        name = "FIREBASE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.firebase_api_key.secret_id
            version = "1"
          }
        }
      }

      startup_probe {
        http_get {
          path = "/health"
          port = 8080
        }
      }
    }
  }

  lifecycle {
    # GitHub Actions updates the image and gcloud metadata.
    ignore_changes = [client, client_version, template[0].containers[0].image]
  }

  depends_on = [
    google_project_service.nacho["run.googleapis.com"],
    google_firebaserules_release.nacho,
    google_project_iam_member.firestore,
    google_project_iam_member.auth_sessions,
    google_secret_manager_secret_iam_member.firebase_api_key,
  ]
}

output "image_repository" {
  description = "Ruta de la imagen de la API en Artifact Registry."
  value       = local.image_repository
}

output "api_url" {
  description = "URL de Cloud Run después de publicar la imagen."
  value       = one(google_cloud_run_v2_service.nacho[*].uri)
}
