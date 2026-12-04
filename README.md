# Nacho API

API de una mascota digital hecha con FastAPI. Firebase Authentication gestiona las cuentas y Firestore guarda el estado de Nacho. Cada cuenta puede tener una mascota.

## Ejecutar en local

Requiere `uv`, Firebase CLI y Java 21. Instala las dependencias desde la raíz del proyecto.

```sh
uv sync --locked
firebase emulators:start --project demo-nacho --only auth,firestore
```

En otra terminal, desde la misma carpeta:

```sh
export FIREBASE_PROJECT_ID=demo-nacho
export FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099
export FIRESTORE_EMULATOR_HOST=127.0.0.1:8080
uv run --locked uvicorn api.main:app --host 127.0.0.1 --port 8010
```

Abre [Swagger](http://127.0.0.1:8010/docs) o usa Postman.

1. Envía `POST /auth/register` con el cuerpo de ejemplo. Si ese correo ya existe, cambia la dirección o pasa al login.
2. Envía `POST /auth/login` con el mismo cuerpo. La respuesta incluye `access_token` y `expires_in` en segundos.
3. Envía `GET /auth/me` con el JWT en `Authorization: Bearer <access_token>`. En Swagger, pega el token en **Authorize**.
4. Envía `POST /pet` con `{"name": "Luna"}` para elegir el nombre. Si omites el nombre o el cuerpo, la mascota se llama Nacho. El nombre admite de 1 a 30 caracteres tras quitar los espacios de los extremos. Un segundo intento con la misma cuenta devuelve `409`.
5. Envía `GET /pet` para consultar el estado de Nacho tras aplicar el tiempo pendiente. Si aún no tienes mascota, la API devuelve `404`.
6. Envía `POST /pet/care` con un cuerpo como `{"action": "feed"}`. La respuesta muestra el estado después del cuidado.
7. Envía `PATCH /pet` con `{"name": "Nachito"}` para cambiar el nombre. Acepta de 1 a 30 caracteres tras quitar los espacios de los extremos.
8. Envía `GET /pet/history` para ver los últimos 20 cuidados, del más reciente al más antiguo. Cada registro muestra la acción, la fecha y el estado que dejó. Firestore guarda el cambio y su registro en la misma transacción. Los cuidados que dejan el estado igual no generan registros.
9. Envía `POST /auth/logout` para cerrar todas las sesiones de tu cuenta. Firebase revoca los tokens y la API responde con `204`.

```json
{
    "email": "cuidador@example.com",
    "password": "NachoLocal-42"
}
```

El registro exige una contraseña de 8 a 128 caracteres. Usa cuentas de prueba en el emulador.

Para ejecutar la API con Firebase real, configura `FIREBASE_PROJECT_ID` y `FIREBASE_API_KEY` del mismo proyecto, habilita el inicio de sesión con correo y contraseña y usa las credenciales de la cuenta de servicio del backend. Las variables de los emuladores son solo para el entorno local.

| Acción | Efecto |
|---|---|
| `feed` | Reduce el hambre en 25, con un mínimo de 0. |
| `sleep` | Pone a la mascota a dormir. |
| `wake` | Despierta a la mascota. |
| `clean` | Aumenta la higiene en 30, con un máximo de 100. |
| `play` | Sube la felicidad en 20, hasta 100, y consume 15 de energía. Si Nacho duerme o tiene menos de 15 de energía, devuelve `409`. |

`GET /health` responde con `{"status": "ok"}` sin token. Comprueba que la API está en ejecución.

Cada 15 minutos el hambre sube 2 y la higiene baja 1. La energía baja 2 si Nacho está despierto y sube 3 si duerme. Después de esos cambios, la salud baja 2 si el hambre es de 80 o más, o si la energía o la higiene son de 20 o menos. En los demás casos, recupera 1. Todos los indicadores se mantienen entre 0 y 100.

La API procesa los intervalos completos al consultar a Nacho o antes de aplicar un cuidado. Firestore guarda el estado y `last_simulated_at` en la misma transacción. Si pasaron 37 minutos, la API procesa 30 y conserva los 7 restantes. Si Nacho duerme o despierta a mitad de un intervalo, el cálculo usa el estado de sueño que tenga cuando se procese ese intervalo.

## Pruebas

Con los emuladores activos, ejecuta `uv run --locked python -m pytest`. Las pruebas cubren autenticación y cierre de sesiones, cuidados, historial, aislamiento entre cuentas y la simulación ante solicitudes simultáneas.

## Desplegar en Google Cloud

[Terraform y GitHub Actions](infra/README.md) describe la preparación del proyecto y la publicación de la API en Cloud Run.
