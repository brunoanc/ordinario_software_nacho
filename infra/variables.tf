variable "project_id" {
  description = "ID del proyecto dedicado a Nacho, con facturación y Firebase habilitados."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id)) && !startswith(var.project_id, "demo-")
    error_message = "Usa el ID de un proyecto real de Google Cloud, separado de demo-nacho."
  }
}

variable "region" {
  description = "Región común de Cloud Run, Artifact Registry y Firestore."
  type        = string
  default     = "us-central1"
}

variable "image_tag" {
  description = "Etiqueta publicada en Artifact Registry. Omítela al crear los recursos iniciales."
  type        = string
  default     = null

  validation {
    condition     = var.image_tag == null ? true : can(regex("^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$", var.image_tag))
    error_message = "Usa una etiqueta de imagen válida."
  }
}
