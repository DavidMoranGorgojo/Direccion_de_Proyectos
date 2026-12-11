-- Esquema único de ARSOFT en PostgreSQL + pgvector (embeddings BGE-M3 de 1024 dimensiones).
-- Incluye los esquemas «conocimiento» y «aplicacion»; el contenedor Apptainer lo inicializa al crear PGDATA.
-- Es idempotente y el arranque lo reaplica para completar instalaciones existentes.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS conocimiento;

CREATE TABLE IF NOT EXISTS conocimiento.indice_version (
    version            TEXT PRIMARY KEY,
    modelo_embeddings  TEXT NOT NULL,
    dimensiones        INTEGER NOT NULL,
    prefijo_passage    TEXT NOT NULL DEFAULT '',
    tokenizador        TEXT,
    n_chunks           INTEGER NOT NULL DEFAULT 0,
    creado_en          TIMESTAMPTZ NOT NULL DEFAULT now(),
    activo             BOOLEAN NOT NULL DEFAULT false
);
-- Solo una versión activa: la que atiende las búsquedas
CREATE UNIQUE INDEX IF NOT EXISTS indice_version_una_activa
    ON conocimiento.indice_version (activo) WHERE activo;

CREATE TABLE IF NOT EXISTS conocimiento.documento (
    doc_id              TEXT PRIMARY KEY,          -- HTM240-PRC-003@2.0
    codigo              TEXT NOT NULL,             -- HTM240-PRC-003
    tipo_documento      TEXT NOT NULL,
    titulo              TEXT NOT NULL,
    version_documento   TEXT NOT NULL,
    fecha_revision      DATE,
    obsoleto            BOOLEAN NOT NULL,
    sustituido_por      TEXT,
    versiones_vehiculo  TEXT[] NOT NULL,
    vigente_para        TEXT[] NOT NULL DEFAULT '{}'
);

-- La clave es (indice_version, chunk_id): el chunk_id es estable entre versiones del índice y
-- la versión anterior se conserva mientras se carga la nueva.
CREATE TABLE IF NOT EXISTS conocimiento.chunk (
    indice_version     TEXT NOT NULL REFERENCES conocimiento.indice_version (version) ON DELETE CASCADE,
    chunk_id           TEXT NOT NULL,
    doc_id             TEXT NOT NULL REFERENCES conocimiento.documento (doc_id),
    documento          TEXT NOT NULL,
    texto              TEXT NOT NULL,
    seccion            TEXT NOT NULL,
    pagina             INTEGER NOT NULL,
    orden_en_seccion   INTEGER NOT NULL,
    versiones          TEXT[] NOT NULL,
    componente         TEXT NOT NULL,
    tipo_documento     TEXT NOT NULL,
    obsoleto           BOOLEAN NOT NULL,
    sustituido_por     TEXT,
    vigente_para       TEXT[] NOT NULL DEFAULT '{}',
    fecha_revision     DATE,
    version_documento  TEXT NOT NULL,
    afectado_por       TEXT[] NOT NULL DEFAULT '{}',
    ids_referenciados  TEXT[] NOT NULL DEFAULT '{}',
    embedding          vector(1024) NOT NULL,
    PRIMARY KEY (indice_version, chunk_id)
);
-- Búsqueda vectorial exacta (sin índice aproximado) con el volumen previsto; ver §6.1 del diseño
CREATE INDEX IF NOT EXISTS chunk_vecinos ON conocimiento.chunk (indice_version, doc_id, seccion, orden_en_seccion);
CREATE INDEX IF NOT EXISTS chunk_versiones ON conocimiento.chunk USING gin (versiones);
CREATE INDEX IF NOT EXISTS chunk_ids_referenciados ON conocimiento.chunk USING gin (ids_referenciados);

CREATE TABLE IF NOT EXISTS conocimiento.catalogo (
    nombre     TEXT NOT NULL,                      -- codigos | terminos | vehiculos | componentes
    version    TEXT NOT NULL REFERENCES conocimiento.indice_version (version) ON DELETE CASCADE,
    contenido  JSONB NOT NULL,
    activo     BOOLEAN NOT NULL DEFAULT false,
    creado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (nombre, version)
);

-- =====================================================================================================
-- Esquema «aplicacion»: usuarios, chats, mensajes, registro de consultas y valoraciones.
-- =====================================================================================================

CREATE SCHEMA IF NOT EXISTS aplicacion;

-- CTR-005 · Usuarios
CREATE TABLE IF NOT EXISTS aplicacion.usuario (
    id              BIGSERIAL PRIMARY KEY,
    nombre_usuario  TEXT        NOT NULL UNIQUE CHECK (nombre_usuario = lower(nombre_usuario) AND nombre_usuario <> ''),
    nombre          TEXT        NOT NULL,
    password_hash   TEXT        NOT NULL,              -- bcrypt; la contraseña nunca se guarda
    rol             TEXT        NOT NULL DEFAULT 'usuario' CHECK (rol IN ('usuario', 'admin')),
    activo          BOOLEAN     NOT NULL DEFAULT true,
    creado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    ultimo_login    TIMESTAMPTZ
);

-- CTR-006 · Chats. La clave es el conversacion_id de CTR-001, que genera Backend en la primera pregunta.
CREATE TABLE IF NOT EXISTS aplicacion.chat (
    conversacion_id TEXT        PRIMARY KEY CHECK (conversacion_id <> '' AND length(conversacion_id) <= 128),
    usuario_id      BIGINT      NOT NULL REFERENCES aplicacion.usuario (id) ON DELETE CASCADE,
    titulo          TEXT        NOT NULL DEFAULT 'Nuevo chat',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_usuario_reciente ON aplicacion.chat (usuario_id, updated_at DESC);

-- CTR-006 · Mensajes. Una pregunta y su respuesta comparten trace_id.
CREATE TABLE IF NOT EXISTS aplicacion.mensaje (
    orden           BIGSERIAL   PRIMARY KEY,           -- orden estable dentro del chat
    message_id      TEXT        NOT NULL UNIQUE DEFAULT gen_random_uuid()::text,
    conversacion_id TEXT        NOT NULL REFERENCES aplicacion.chat (conversacion_id) ON DELETE CASCADE,
    trace_id        TEXT        NOT NULL DEFAULT '',
    role            TEXT        NOT NULL CHECK (role IN ('user', 'assistant')),
    contenido       TEXT        NOT NULL,
    estado          TEXT        NOT NULL DEFAULT '',   -- estado CTR-001 de la respuesta
    codigo_error    TEXT        NOT NULL DEFAULT '',
    fuentes         JSONB       NOT NULL DEFAULT '[]', -- [{chunk_id, documento, seccion, pagina, versiones, obsoleto}]
    "timestamp"     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mensaje_por_chat ON aplicacion.mensaje (conversacion_id, orden);

-- CTR-003 · Registro de consultas. Se conserva aunque se borre el chat o el usuario.
CREATE TABLE IF NOT EXISTS aplicacion.registro_consulta (
    id              BIGSERIAL   PRIMARY KEY,
    trace_id        TEXT        NOT NULL DEFAULT '',
    usuario_id      BIGINT      REFERENCES aplicacion.usuario (id) ON DELETE SET NULL,
    conversacion_id TEXT,
    tipo            TEXT        NOT NULL DEFAULT 'consulta' CHECK (tipo IN ('consulta', 'vectorial', 'lexica')),
    pregunta        TEXT        NOT NULL,
    estado          TEXT        NOT NULL,              -- estado CTR-001 (respuesta, aclaracion, error…)
    codigo_error    TEXT        NOT NULL DEFAULT '',
    num_fuentes     INTEGER     NOT NULL DEFAULT 0,
    chunk_ids       TEXT[]      NOT NULL DEFAULT '{}',
    latencia_ms     DOUBLE PRECISION,
    creado_en       TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Tokens que gastó la consulta en cada modelo del clúster. Nulos si no se midieron (consultas anteriores).
ALTER TABLE aplicacion.registro_consulta
    ADD COLUMN IF NOT EXISTS tokens_rapido_entrada  INTEGER CHECK (tokens_rapido_entrada  >= 0),
    ADD COLUMN IF NOT EXISTS tokens_rapido_salida   INTEGER CHECK (tokens_rapido_salida   >= 0),
    ADD COLUMN IF NOT EXISTS tokens_potente_entrada INTEGER CHECK (tokens_potente_entrada >= 0),
    ADD COLUMN IF NOT EXISTS tokens_potente_salida  INTEGER CHECK (tokens_potente_salida  >= 0);
CREATE INDEX IF NOT EXISTS registro_por_fecha ON aplicacion.registro_consulta (creado_en DESC);
CREATE INDEX IF NOT EXISTS registro_por_usuario ON aplicacion.registro_consulta (usuario_id, creado_en DESC);
-- CTR-001 · POST /valoracion busca la respuesta por usuario y trace_id.
CREATE INDEX IF NOT EXISTS registro_por_trace ON aplicacion.registro_consulta (usuario_id, trace_id);

-- CTR-001 · Valoración de la utilidad de una respuesta. Una por usuario y respuesta (trace_id): valorar
-- de nuevo la misma respuesta actualiza la fila. No hay clave foránea a registro_consulta porque su
-- trace_id no es único; la pertenencia se comprueba contra el registro al guardar.
CREATE TABLE IF NOT EXISTS aplicacion.valoracion (
    id              BIGSERIAL   PRIMARY KEY,
    trace_id        TEXT        NOT NULL CHECK (trace_id <> ''),
    usuario_id      BIGINT      NOT NULL REFERENCES aplicacion.usuario (id) ON DELETE CASCADE,
    util            BOOLEAN     NOT NULL,
    creado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (usuario_id, trace_id)
);
-- Solo en los votos negativos: el motivo que escribe el técnico y una copia de la respuesta, para que el
-- administrador la siga viendo aunque se borre el chat.
ALTER TABLE aplicacion.valoracion
    ADD COLUMN IF NOT EXISTS motivo    TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS respuesta TEXT NOT NULL DEFAULT '';

-- Incidencias: conversaciones escaladas a un especialista (docs/INCIDENCIAS.md). La conversación se copia
-- al escalar y no hay clave foránea al chat: borrar el chat o el usuario no borra el histórico.
CREATE TABLE IF NOT EXISTS aplicacion.incidencia (
    id              BIGSERIAL   PRIMARY KEY,
    usuario_id      BIGINT      REFERENCES aplicacion.usuario (id) ON DELETE SET NULL,
    conversacion_id TEXT        NOT NULL,
    conversacion    JSONB       NOT NULL,              -- [{role, contenido, estado, codigo_error, fuentes, timestamp}]
    comentario      TEXT        NOT NULL DEFAULT '',   -- notas del técnico al escalar
    resumen         TEXT        NOT NULL,
    estado          TEXT        NOT NULL DEFAULT 'abierta' CHECK (estado IN ('abierta', 'en_curso', 'resuelta')),
    causa           TEXT        NOT NULL DEFAULT '',
    solucion        TEXT        NOT NULL DEFAULT '',
    resuelta_por    BIGINT      REFERENCES aplicacion.usuario (id) ON DELETE SET NULL,
    creada_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizada_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    resuelta_en     TIMESTAMPTZ,
    CHECK (estado <> 'resuelta' OR (causa <> '' AND solucion <> ''))
);
-- Como mucho una incidencia sin resolver por conversación
CREATE UNIQUE INDEX IF NOT EXISTS incidencia_una_pendiente
    ON aplicacion.incidencia (conversacion_id) WHERE estado <> 'resuelta';
-- Responsable cuando quien la abrió se da de baja; si es nulo, la lleva su autor.
ALTER TABLE aplicacion.incidencia
    ADD COLUMN IF NOT EXISTS asignada_a BIGINT REFERENCES aplicacion.usuario (id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS incidencia_por_usuario ON aplicacion.incidencia (usuario_id, creada_en DESC);
