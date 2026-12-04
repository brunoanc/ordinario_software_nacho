# Despliegue de Nacho

El entorno usa el proyecto `nacho-ordinario-2026` en `us-central1`. Terraform prepara Firestore, Artifact Registry, Secret Manager y Cloud Run. GitHub Actions publica las siguientes revisiones de la API desde `main`. La identidad de GitHub solo puede subir imágenes al repositorio de Nacho y actualizar su servicio en Cloud Run.

## Preparación inicial

Vincula facturación al proyecto de Nacho y habilita Firebase Authentication con correo y contraseña. Obtén la clave web del mismo proyecto. Si la base de Firestore o sus reglas ya existen, impórtalas antes de aplicar el plan. La región de la base se elige una vez al crearla.

Desde la raíz del repositorio, autentica `gcloud` y Terraform. Guarda estos valores en `infra/terraform.tfvars`.

```hcl
project_id = "nacho-ordinario-2026"
region     = "us-central1"
```

```sh
gcloud auth login
gcloud auth application-default login
terraform -chdir=infra init
terraform -chdir=infra plan
terraform -chdir=infra apply
```

El primer plan prepara los recursos base sin crear el servicio de Cloud Run. El estado de Terraform se guarda en local. Conserva `infra/terraform.tfstate` fuera de Git para los próximos cambios.

Carga la clave en Secret Manager sin escribirla en el historial de la terminal. La plantilla de Cloud Run usa la versión `1` del secreto.

```bash
read -rsp "Clave web de Firebase: " NACHO_FIREBASE_KEY
printf '\n'
printf '%s' "$NACHO_FIREBASE_KEY" | gcloud secrets versions add nacho-firebase-api-key \
  --project=nacho-ordinario-2026 --data-file=-
unset NACHO_FIREBASE_KEY
```

Publica la primera imagen y agrega `image_tag = "bootstrap"` a `infra/terraform.tfvars` para que Terraform cree el servicio con esa imagen. Conserva el valor en el archivo entre ejecuciones.

```sh
gcloud auth configure-docker us-central1-docker.pkg.dev
NACHO_IMAGE="$(terraform -chdir=infra output -raw image_repository):bootstrap"
docker build --platform linux/amd64 --tag "$NACHO_IMAGE" .
docker push "$NACHO_IMAGE"
terraform -chdir=infra plan
terraform -chdir=infra apply
curl --fail "$(terraform -chdir=infra output -raw api_url)/health"
```

## GitHub Actions

Configura estas variables en el repositorio `brunoanc/ordinario_software_nacho`. Sus valores identifican el proyecto y las cuentas, y se pueden guardar como variables de Actions.

| Variable | Valor |
|---|---|
| `GCP_PROJECT_ID` | `nacho-ordinario-2026` |
| `GCP_REGION` | `us-central1` |
| `WIF_PROVIDER` | `terraform -chdir=infra output -raw wif_provider` |
| `DEPLOYER_SERVICE_ACCOUNT` | `terraform -chdir=infra output -raw deployer_service_account` |

El workflow `Deploy Nacho` responde a cambios del backend en `main` y también se puede ejecutar desde **Actions**. Usa credenciales temporales de Google Cloud, etiqueta la imagen con el commit y comprueba `GET /health` tras publicar la revisión. Terraform conserva la configuración del servicio y GitHub Actions actualiza su imagen.

Cloud Run recibe consultas por HTTPS y FastAPI valida los JWT en las rutas protegidas. Firestore aplica las reglas de `firestore.rules` a los clientes directos. La API accede mediante su cuenta de servicio.
