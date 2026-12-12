#!/usr/bin/env bash
# Huella estable de los archivos que alimentan cada SIF. ROOT debe señalar al repo.
image_source_files() {
  local name="$1"
  local input
  local -a inputs=()
  case "$name" in
    postgres)
      inputs=("$ROOT/Backend/apptainer/postgres.def" "$ROOT/Backend/db/init")
      ;;
    backend)
      inputs=("$ROOT/Backend/apptainer/backend.def" "$ROOT/Backend/api/requirements.txt"
        "$ROOT/Backend/api/app" "$ROOT/shared/arsoft_http.py")
      ;;
    ingesta)
      inputs=("$ROOT/Backend/apptainer/ingesta.def" "$ROOT/Backend/ingesta"
        "$ROOT/Backend/db/init/01_conocimiento.sql")
      ;;
    agentes)
      inputs=("$ROOT/Agents/apptainer/agentes.def" "$ROOT/Agents/__init__.py" "$ROOT/Agents/requirements.txt"
        "$ROOT/Agents/service.py" "$ROOT/Agents/Agent_2"
        "$ROOT/Agents/agente1/__init__.py" "$ROOT/Agents/agente1/core.py"
        "$ROOT/Agents/agente1/cliente_cluster.py" "$ROOT/Agents/agente1/cliente_backend.py"
        "$ROOT/shared/arsoft_http.py")
      ;;
    frontend)
      inputs=("$ROOT/Frontend/apptainer/frontend.def" "$ROOT/Frontend")
      ;;
    *)
      printf 'Servicio desconocido para calcular huella: %s\n' "$name" >&2
      return 2
      ;;
  esac

  for input in "${inputs[@]}"; do
    if [[ -f "$input" ]]; then
      printf '%s\0' "$input"
    elif [[ -d "$input" ]]; then
      find "$input" \
        -type d \( -name .git -o -name .venv -o -name venv -o -name env \
          -o -name __pycache__ -o -name .pytest_cache -o -name .mypy_cache \
          -o -name .ruff_cache -o -name node_modules -o -name .tmp \
          -o -name salida_ingesta -o -name htmlcov -o -name dist -o -name build \) -prune -o \
        -type f ! -name '*.pyc' ! -name '*.pyo' ! -name '*.log' \
          ! -name '*.sqlite3' ! -name '*.sif' ! -name .coverage \
          ! -name coverage.xml ! -name agente1_registros.jsonl \
          ! -name offline_registros_pendientes.jsonl -print0
    fi
  done
}

image_source_fingerprint() {
  local name="$1"
  image_source_files "$name" | sort -zu | xargs -0 -r sha256sum | sha256sum | awk '{print $1}'
}

image_source_mtime_newer_than() {
  local name="$1"
  local image="$2"
  local source_file
  while IFS= read -r -d '' source_file; do
    if [[ "$source_file" -nt "$image" ]]; then return 0; fi
  done < <(image_source_files "$name")
  return 1
}
