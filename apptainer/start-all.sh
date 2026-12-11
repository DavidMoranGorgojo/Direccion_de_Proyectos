#!/usr/bin/env bash
# Levanta el stack local ARSOFT con Apptainer y abre el Frontend conectado.
# La línea siguiente acaba en '#' para funcionar aunque el archivo tenga finales CRLF de Windows.
if grep -lq $'\r' "$0" "$(dirname "$0")"/*.sh 2>/dev/null; then echo "[ARSOFT] ERROR: scripts de apptainer/ con finales CRLF de Windows. Arréglalo con: sed -i 's/\r\$//' apptainer/*.sh  (o clona el repo desde Ubuntu)" >&2; exit 1; fi #
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/image-fingerprint.sh"
CONFIG_DIR="$(printenv ARSOFT_CONFIG_DIR || true)"
[[ -n "$CONFIG_DIR" ]] || CONFIG_DIR="$HOME/.config/arsoft"
ENV_FILE="$(printenv ARSOFT_LOCAL_ENV || true)"
[[ -n "$ENV_FILE" ]] || ENV_FILE="$CONFIG_DIR/local.env"
AGENTS_ENV="$(printenv ARSOFT_AGENTS_ENV || true)"
[[ -n "$AGENTS_ENV" ]] || AGENTS_ENV="$CONFIG_DIR/agentes.env"
IMAGES="$(printenv ARSOFT_IMAGES_DIR || true)"
[[ -n "$IMAGES" ]] || IMAGES="$HOME/arsoft-images"
STATE="$(printenv ARSOFT_STATE_DIR || true)"
[[ -n "$STATE" ]] || STATE="$HOME/arsoft-state"
MANUALES="$(printenv ARSOFT_MANUALES_DIR || true)"
[[ -n "$MANUALES" ]] || MANUALES="$ROOT/data/manuales"
INGESTA_MODE="$(printenv ARSOFT_INGESTA || true)"
[[ -n "$INGESTA_MODE" ]] || INGESTA_MODE=auto

OWN_DB=0
OWN_API=0
OWN_AGENTS=0
log() { printf '[ARSOFT] %s\n' "$*"; }
fail() { printf '[ARSOFT] ERROR: %s\n' "$*" >&2; exit 1; }
set_env_value() {
  env_file="$1"
  env_key="$2"
  env_value="$3"
  if grep -q "^$env_key=" "$env_file"; then
    sed -i "s|^$env_key=.*|$env_key=$env_value|" "$env_file"
  else
    printf '%s=%s\n' "$env_key" "$env_value" >> "$env_file"
  fi
}
has_instance() { grep -Eq "^$1[[:space:]]" <<< "$2"; }
needs_rebuild() {
  local name="$1"
  local image="$IMAGES/$name.sif"
  local fingerprint_file="$IMAGES/.arsoft-$name.source-fingerprint"
  local current_fingerprint
  local recorded_fingerprint
  [[ -f "$image" ]] || return 0
  if [[ ! -f "$fingerprint_file" ]]; then
    # Migración de SIF anteriores: usa fechas una sola vez; si parecen actuales,
    # registra su huella para que los siguientes arranques comparen contenido.
    if image_source_mtime_newer_than "$name" "$image"; then return 0; fi
    current_fingerprint="$(image_source_fingerprint "$name")"
    printf '%s\n' "$current_fingerprint" > "$fingerprint_file" || return 0
    return 1
  fi
  current_fingerprint="$(image_source_fingerprint "$name")"
  IFS= read -r recorded_fingerprint < "$fingerprint_file" || return 0
  [[ "$current_fingerprint" != "$recorded_fingerprint" ]]
}
instance_list() { apptainer instance list 2>/dev/null || true; }

cleanup() {
  status=$?
  trap - EXIT INT TERM
  if (( OWN_AGENTS )); then apptainer instance stop arsoft-agentes >/dev/null 2>&1 || true; fi
  if (( OWN_API )); then apptainer instance stop arsoft-api >/dev/null 2>&1 || true; fi
  if (( OWN_DB )); then apptainer instance stop arsoft-db >/dev/null 2>&1 || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "$1" == "--help" || "$1" == "-h" ]]; then
  cat <<'HELP'
Uso: bash apptainer/start-all.sh

Construye imágenes ausentes, inicia PostgreSQL, Backend y Agentes, ejecuta
la ingesta si encuentra PDF nuevos y abre el Frontend conectado. Ctrl+C
cierra el Frontend y detiene solo las instancias que inició este comando.

Variables: ARSOFT_MANUALES_DIR, ARSOFT_INGESTA=auto|siempre|nunca,
ARSOFT_IMAGES_DIR, ARSOFT_STATE_DIR, ARSOFT_LOCAL_ENV, ARSOFT_AGENTS_ENV,
ARSOFT_SEED_DEV_USERS=0, ARSOFT_APPTAINER_GPU=1.

Configuración de Agentes (en ~/.config/arsoft/agentes.env, ver
apptainer/.env.agentes.example): USE_REAL_AGENT2=1|0, OLLAMA_URL, OLLAMA_MODEL,
OLLAMA_TIMEOUT_S, LLM_PROVIDER=legio, LLM_BASE_URL, LLM_KEY, LLM_ROL_RAPIDO,
LLM_ROL_POTENTE, LLM_TIMEOUT_S, BACKEND_URL, AGENT2_BACKEND_BASE_URL.
Si Agentes ya estaban arrancados con otra configuración, se reinician.
HELP
  exit 0
fi
[[ "$#" -eq 0 ]] || fail "No se admiten argumentos. Usa --help para ver la configuración."
for bin in apptainer curl python3 openssl sha256sum; do
  command -v "$bin" >/dev/null 2>&1 || fail "No encuentro '$bin' en Ubuntu."
done
display="$(printenv DISPLAY || true)"
[[ -n "$display" ]] || fail "No hay DISPLAY. Ejecuta el comando en Ubuntu con WSLg o una sesión gráfica X11."

mkdir -p "$CONFIG_DIR" "$(dirname "$ENV_FILE")" "$(dirname "$AGENTS_ENV")"
chmod 700 "$CONFIG_DIR"

# En una instalación nueva se generan secretos locales una sola vez. Nunca se imprimen.
if [[ ! -f "$ENV_FILE" ]]; then
  service_token="$(openssl rand -hex 32)"
  postgres_password="$(openssl rand -hex 32)"
  jwt_secret="$(openssl rand -hex 32)"
  cat > "$ENV_FILE" <<EOF
# Generado por apptainer/start-all.sh. Solo para desarrollo local.
POSTGRES_USER=arsoft
POSTGRES_DB=arsoft
POSTGRES_PASSWORD=$postgres_password
AGENTES_URL=http://127.0.0.1:8001
ARSOFT_SERVICE_TOKEN=$service_token
ARSOFT_JWT_SECRET=$jwt_secret
ARSOFT_SEED_DEV_USERS=1
ARSOFT_INGESTA=auto
ARSOFT_AGENT_TIMEOUT_SECONDS=210
EOF
  chmod 600 "$ENV_FILE"
  log "Configuración local creada en $ENV_FILE."
fi
# Acepta los finales CRLF que pueden tener archivos editados desde Windows.
chmod 600 "$ENV_FILE"
ARSOFT_AGENT_TIMEOUT_SECONDS="$(printenv ARSOFT_AGENT_TIMEOUT_SECONDS || true)"
[[ -n "$ARSOFT_AGENT_TIMEOUT_SECONDS" ]] || ARSOFT_AGENT_TIMEOUT_SECONDS=210
# shellcheck disable=SC1090
source <(sed 's/\r$//' "$ENV_FILE")
[[ -n "$ARSOFT_AGENT_TIMEOUT_SECONDS" ]] || ARSOFT_AGENT_TIMEOUT_SECONDS=210
if [[ -z "$POSTGRES_PASSWORD" || "$POSTGRES_PASSWORD" == "CAMBIAR_ANTES_DE_USAR" ]]; then
  POSTGRES_PASSWORD="$(openssl rand -hex 32)"
  set_env_value "$ENV_FILE" POSTGRES_PASSWORD "$POSTGRES_PASSWORD"
fi
if [[ -z "$ARSOFT_SERVICE_TOKEN" ]]; then
  ARSOFT_SERVICE_TOKEN="$(openssl rand -hex 32)"
  set_env_value "$ENV_FILE" ARSOFT_SERVICE_TOKEN "$ARSOFT_SERVICE_TOKEN"
fi
if [[ -z "$ARSOFT_JWT_SECRET" ]]; then
  ARSOFT_JWT_SECRET="$(openssl rand -hex 32)"
  set_env_value "$ENV_FILE" ARSOFT_JWT_SECRET "$ARSOFT_JWT_SECRET"
fi
chmod 600 "$ENV_FILE"
[[ -n "$POSTGRES_USER" ]] || fail "Falta POSTGRES_USER en $ENV_FILE."
[[ -n "$POSTGRES_DB" ]] || fail "Falta POSTGRES_DB en $ENV_FILE."
[[ -n "$POSTGRES_PASSWORD" && "$POSTGRES_PASSWORD" != "CAMBIAR_ANTES_DE_USAR" ]] ||
  fail "Configura POSTGRES_PASSWORD en $ENV_FILE."
[[ -n "$ARSOFT_SERVICE_TOKEN" ]] || fail "Falta ARSOFT_SERVICE_TOKEN en $ENV_FILE."
LOCAL_SERVICE_TOKEN="$ARSOFT_SERVICE_TOKEN"
SEED_USERS="$ARSOFT_SEED_DEV_USERS"
[[ -n "$SEED_USERS" ]] || SEED_USERS=1
[[ -n "$ARSOFT_INGESTA" ]] && INGESTA_MODE="$ARSOFT_INGESTA"
[[ -n "$ARSOFT_MANUALES_DIR" ]] && MANUALES="$ARSOFT_MANUALES_DIR"

if [[ ! -f "$AGENTS_ENV" ]]; then
  cat > "$AGENTS_ENV" <<EOF
# Generado por apptainer/start-all.sh. Ver apptainer/.env.agentes.example para Legio.
ARSOFT_SERVICE_TOKEN=$LOCAL_SERVICE_TOKEN
OLLAMA_URL=http://127.0.0.1:11434/v1
OLLAMA_MODEL=qwen2.5:14b
OLLAMA_TIMEOUT_S=150
OLLAMA_REASONING_EFFORT=none
USE_REAL_AGENT2=0
BACKEND_URL=http://127.0.0.1:8000
AGENT2_BACKEND_BASE_URL=http://127.0.0.1:8000
ARSOFT_ENV=production
EOF
  chmod 600 "$AGENTS_ENV"
  log "Configuración de Agentes creada en $AGENTS_ENV."
fi
chmod 600 "$ENV_FILE" "$AGENTS_ENV"
# Lo indicado al lanzar el comando manda sobre agentes.env: se guarda antes de cargarlo.
cli_ollama_timeout="$(printenv OLLAMA_TIMEOUT_S || true)"
cli_reasoning_effort="$(printenv OLLAMA_REASONING_EFFORT || true)"
cli_real_agent2="$(printenv USE_REAL_AGENT2 || true)"
OLLAMA_TIMEOUT_S=150
OLLAMA_REASONING_EFFORT=none
USE_REAL_AGENT2=0
BACKEND_URL=http://127.0.0.1:8000
# shellcheck disable=SC1090
source <(sed 's/\r$//' "$AGENTS_ENV")
if [[ -z "$ARSOFT_SERVICE_TOKEN" ]]; then
  ARSOFT_SERVICE_TOKEN="$LOCAL_SERVICE_TOKEN"
  set_env_value "$AGENTS_ENV" ARSOFT_SERVICE_TOKEN "$LOCAL_SERVICE_TOKEN"
  source <(sed 's/\r$//' "$AGENTS_ENV")
fi
chmod 600 "$AGENTS_ENV"
[[ "$ARSOFT_SERVICE_TOKEN" == "$LOCAL_SERVICE_TOKEN" ]] ||
  fail "ARSOFT_SERVICE_TOKEN debe coincidir en $ENV_FILE y $AGENTS_ENV."
ARSOFT_SERVICE_TOKEN="$LOCAL_SERVICE_TOKEN"
[[ -z "$cli_ollama_timeout" ]] || OLLAMA_TIMEOUT_S="$cli_ollama_timeout"
[[ -z "$cli_reasoning_effort" ]] || OLLAMA_REASONING_EFFORT="$cli_reasoning_effort"
[[ -z "$cli_real_agent2" ]] || USE_REAL_AGENT2="$cli_real_agent2"
[[ -n "$OLLAMA_URL" ]] || OLLAMA_URL=http://127.0.0.1:11434/v1
[[ -n "$OLLAMA_MODEL" ]] || OLLAMA_MODEL=qwen2.5:14b
[[ -n "$AGENT2_BACKEND_BASE_URL" ]] || AGENT2_BACKEND_BASE_URL=http://127.0.0.1:8000
[[ -n "$OLLAMA_TIMEOUT_S" ]] || OLLAMA_TIMEOUT_S=150
[[ -n "$BACKEND_URL" ]] || BACKEND_URL=http://127.0.0.1:8000
[[ -n "$OLLAMA_REASONING_EFFORT" ]] || OLLAMA_REASONING_EFFORT=none
case "$USE_REAL_AGENT2" in
  1|true|yes) USE_REAL_AGENT2=1 ;;
  0|false|no) USE_REAL_AGENT2=0 ;;
  *) fail "USE_REAL_AGENT2 debe ser 0 o 1." ;;
esac
case "$INGESTA_MODE" in auto|siempre|nunca) ;; *) fail "ARSOFT_INGESTA debe ser auto, siempre o nunca." ;; esac
case "$SEED_USERS" in
  1|true|yes|si|sí) SEED_USERS=1 ;;
  0|false|no) SEED_USERS=0 ;;
  *) fail "ARSOFT_SEED_DEV_USERS debe ser 1 o 0." ;;
esac

source "$HERE/database-url.sh"
mkdir -p "$IMAGES" "$STATE/agents/huggingface" "$STATE/agents/state" \
  "$STATE/ingesta/salida" "$STATE/cache/huggingface"
chmod 700 "$STATE/agents/state"

# Construye solo las imágenes ausentes. Apptainer ejecuta el %test al final del build.
missing=""
for name in postgres backend ingesta agentes frontend; do
  if needs_rebuild "$name"; then missing="$missing $name"; fi
done
if [[ -n "$missing" ]]; then
  log "Construyendo imágenes ausentes o desactualizadas:$missing (puede tardar)."
  (cd "$ROOT" && ARSOFT_IMAGES_DIR="$IMAGES" bash apptainer/build-all.sh $missing)
fi
for name in postgres backend ingesta agentes frontend; do
  [[ -f "$IMAGES/$name.sif" ]] || fail "No se generó $IMAGES/$name.sif."
done

before="$(instance_list)"
if ! ARSOFT_LOCAL_ENV="$ENV_FILE" ARSOFT_IMAGES_DIR="$IMAGES" ARSOFT_STATE_DIR="$STATE" \
     ARSOFT_MANUALES_DIR="$MANUALES" \
     ARSOFT_AGENT_TIMEOUT_SECONDS="$ARSOFT_AGENT_TIMEOUT_SECONDS" bash "$HERE/start-local.sh"; then
  after="$(instance_list)"
  if ! has_instance arsoft-db "$before" && has_instance arsoft-db "$after"; then OWN_DB=1; fi
  if ! has_instance arsoft-api "$before" && has_instance arsoft-api "$after"; then OWN_API=1; fi
  exit 1
fi
after="$(instance_list)"
if ! has_instance arsoft-db "$before" && has_instance arsoft-db "$after"; then OWN_DB=1; fi
if ! has_instance arsoft-api "$before" && has_instance arsoft-api "$after"; then OWN_API=1; fi

# La ingesta es un proceso puntual. Sin PDF, el stack básico sigue arrancando.
pdf_found=0
if [[ -d "$MANUALES" ]] && find "$MANUALES" -type f -iname '*.pdf' -print -quit | grep -q .; then
  pdf_found=1
fi
active_index="$(APPTAINERENV_PGPASSWORD="$POSTGRES_PASSWORD" apptainer exec --cleanenv instance://arsoft-db psql -X -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT EXISTS (SELECT 1 FROM conocimiento.indice_version WHERE activo)" 2>/dev/null || true)"
marker="$STATE/ingesta/.corpus.sha256"
if (( pdf_found )) && [[ "$INGESTA_MODE" != "nunca" ]]; then
  corpus_hash="$(find "$MANUALES" -type f -iname '*.pdf' -print0 | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}')"
  # Los documentos sustituidos se indexan marcados como obsoletos: solo se usan si el técnico
  # pregunta por ellos o siguen vigentes para su versión (PRC-003 v1.0 en V1.0).
  fingerprint="${corpus_hash}:incluir-sustituidos-v1"
  previous=""
  [[ -f "$marker" ]] && previous="$(cat "$marker")"
  if [[ "$INGESTA_MODE" == "siempre" || "$fingerprint" != "$previous" || "$active_index" != "t" ]]; then
    log "Ejecutando ingesta de los PDF encontrados en $MANUALES."
    ARSOFT_LOCAL_ENV="$ENV_FILE" ARSOFT_IMAGES_DIR="$IMAGES" ARSOFT_STATE_DIR="$STATE" \
      ARSOFT_MANUALES_DIR="$MANUALES" bash "$HERE/run-ingesta.sh" --cargar --incluir-sustituidos
    printf '%s\n' "$fingerprint" > "$marker"
  else
    log "Los PDF no han cambiado; se conserva la ingesta existente."
  fi
elif (( pdf_found )); then
  log "Ingesta desactivada con ARSOFT_INGESTA=nunca."
else
  log "No hay PDF en $MANUALES; se omite la ingesta. El RAG necesitará documentos para responder."
fi

if (( SEED_USERS )); then
  log "Preparando usuarios locales de desarrollo."
  APPTAINERENV_DATABASE_URL="$DATABASE_URL" \
    apptainer exec --cleanenv instance://arsoft-api python -m app.usuarios_prueba --desarrollo
fi

# Variables que el proceso de Agentes lee de verdad. Con --cleanenv solo llegan las APPTAINERENV_*.
[[ -n "$ARSOFT_ENV" ]] || ARSOFT_ENV=production
AGENT_VARS="ARSOFT_SERVICE_TOKEN ARSOFT_ENV USE_REAL_AGENT2 BACKEND_URL AGENT2_BACKEND_BASE_URL \
OLLAMA_URL OLLAMA_MODEL OLLAMA_MODEL_REDACTOR OLLAMA_TIMEOUT_S OLLAMA_REASONING_EFFORT \
LLM_PROVIDER LLM_BASE_URL LLM_KEY LLM_ROL_RAPIDO LLM_ROL_POTENTE LLM_TIMEOUT_S ARSOFT_FALLBACK_EXTRACTIVO \
AGENT2_RERANK_THRESHOLD"
agent_fingerprint="$(for var in $AGENT_VARS; do printf '%s=%s\n' "$var" "${!var}"; done |
  cat - <(stat -c %Y "$IMAGES/agentes.sif"; echo "gpu=$ARSOFT_APPTAINER_GPU") | sha256sum | awk '{print $1}')"
fingerprint_file="$STATE/agents/state/.config.sha256"

if [[ "$USE_REAL_AGENT2" == "0" ]]; then
  log "AVISO: USE_REAL_AGENT2=0 -> Agentes usan el SIMULADOR del Agente 2, no el índice documental real."
fi
if [[ "$LLM_PROVIDER" == "legio" || "$LLM_PROVIDER" == "cluster" ]]; then
  llm_budget="${LLM_TIMEOUT_S:-$OLLAMA_TIMEOUT_S}"
  log "Proveedor LLM: Legio (${LLM_BASE_URL:-http://localhost:4000/v1}). El túnel SSH debe estar abierto en Ubuntu."
else
  llm_budget="$OLLAMA_TIMEOUT_S"
  log "Proveedor LLM: Ollama ($OLLAMA_URL)."
fi
# Margen para la recuperación del Agente 2 (embedding + reranker en CPU, medido hasta ~40 s).
if ! python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) + 60 <= float(sys.argv[2]) else 1)" \
     "$llm_budget" "$ARSOFT_AGENT_TIMEOUT_SECONDS" 2>/dev/null; then
  log "AVISO: presupuesto LLM ${llm_budget}s + 60s de recuperación supera ARSOFT_AGENT_TIMEOUT_SECONDS=${ARSOFT_AGENT_TIMEOUT_SECONDS}s: Backend puede cortar antes de que Agentes respondan."
fi

if has_instance arsoft-agentes "$(instance_list)"; then
  if [[ -f "$fingerprint_file" && "$(cat "$fingerprint_file")" == "$agent_fingerprint" ]]; then
    log "Agentes ya estaban arrancados con esta configuración; se reutilizan."
  else
    log "Agentes estaban arrancados con otra configuración o imagen; se reinician."
    apptainer instance stop arsoft-agentes >/dev/null
  fi
fi
if ! has_instance arsoft-agentes "$(instance_list)"; then
  for var in $AGENT_VARS; do
    if [[ -n "${!var}" ]]; then export "APPTAINERENV_$var=${!var}"; fi
  done
  if [[ "$ARSOFT_APPTAINER_GPU" == "1" ]]; then
    log "Iniciando Agentes con GPU."
    # En WSL, --nv no monta las librerías de CUDA: están en /usr/lib/wsl.
    gpu_args=(--nv)
    if [[ -d /usr/lib/wsl/lib ]]; then
      gpu_args+=(--bind /usr/lib/wsl --env LD_LIBRARY_PATH=/usr/lib/wsl/lib)
    fi
    apptainer instance start "${gpu_args[@]}" --cleanenv --bind "$STATE/agents:/models" \
      "$IMAGES/agentes.sif" arsoft-agentes
  else
    log "Iniciando Agentes."
    apptainer instance start --cleanenv --bind "$STATE/agents:/models" \
      "$IMAGES/agentes.sif" arsoft-agentes
  fi
  OWN_AGENTS=1
  printf '%s\n' "$agent_fingerprint" > "$fingerprint_file"
  chmod 600 "$fingerprint_file"
fi
for var in $AGENT_VARS; do unset "APPTAINERENV_$var"; done

agent_auth="Authorization: Bearer $LOCAL_SERVICE_TOKEN"
ready=0
for ((attempt=1; attempt<=60; attempt++)); do
  if curl --max-time 2 -fsS -H "$agent_auth" http://127.0.0.1:8001/health >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
(( ready )) || fail "Los Agentes no responden en /health; revisa la instancia arsoft-agentes."

# Disponibilidad real (proveedor LLM y, con USE_REAL_AGENT2=1, índice y modelos del Agente 2).
# La primera vez carga BGE-M3 y el reranker, así que puede tardar; no se interrumpe el arranque.
log "Comprobando proveedor LLM y Agente 2 (la primera vez carga los modelos)."
salud="$(curl --max-time 300 -sS -H "$agent_auth" http://127.0.0.1:8001/agentes/salud 2>/dev/null || true)"
if python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1]).get("status") == "ok" else 1)' "$salud" 2>/dev/null; then
  log "Agentes disponibles: $salud"
else
  log "AVISO: Agentes no están disponibles todavía: ${salud:-sin respuesta}. Backend /ready lo indicará hasta que se resuelva."
fi

if (( SEED_USERS )); then
  log "Comprobando login e historial del Backend."
  login_json="$(curl --max-time 10 -fsS -H 'Content-Type: application/json' \
    -d '{"usuario":"usuario1","contrasena":"usuario123"}' http://127.0.0.1:8000/auth/login)"
  login_token="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' <<< "$login_json")"
  [[ -n "$login_token" ]] || fail "El login de usuario1 no devolvió token."
  curl --max-time 10 -fsS -H "Authorization: Bearer $login_token" \
    http://127.0.0.1:8000/chats |
    python3 -c 'import json,sys; data=json.load(sys.stdin); assert isinstance(data.get("chats"), list)'
  log "Login e historial responden correctamente."
else
  log "No se sembraron usuarios demo; se omite la comprobación automática de login."
fi

log "Comprobando que la imagen del Frontend alcanza al Backend."
frontend_timeout="$(printenv ARSOFT_TIMEOUT_S || true)"
[[ -n "$frontend_timeout" ]] || frontend_timeout=240
apptainer exec --cleanenv --env QT_QPA_PLATFORM=offscreen \
  --env ARSOFT_MODO=real --env ARSOFT_API_URL=http://127.0.0.1:8000 \
  --pwd /opt/arsoft/frontend "$IMAGES/frontend.sif" python -c \
  'import config, urllib.request; assert config.MODO == "real" and config.API_URL == "http://127.0.0.1:8000"; assert urllib.request.urlopen(config.API_URL + "/health", timeout=3).status == 200; print("Frontend conectado al Backend")'

log "Abriendo el Frontend en modo real. Cierra la ventana o pulsa Ctrl+C para terminar."
ARSOFT_MODO=real ARSOFT_API_URL=http://127.0.0.1:8000 ARSOFT_TIMEOUT_S="$frontend_timeout" \
  bash "$HERE/run-frontend.sh"
