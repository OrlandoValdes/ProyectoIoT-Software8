-- =============================================================
-- Proyecto 1 - Sistema IoT de monitoreo acústico
-- Base de datos de prueba (PostgreSQL)
-- Uso:  psql -U postgres -f monitoreo_acustico.sql
-- =============================================================

DROP DATABASE IF EXISTS monitoreo_acustico;
CREATE DATABASE monitoreo_acustico ENCODING 'UTF8';
ALTER DATABASE monitoreo_acustico SET timezone TO 'America/Panama';
\connect monitoreo_acustico

SET client_encoding = 'UTF8';

-- ---------- Tipos ----------
CREATE TYPE modo_operacion AS ENUM ('clase', 'examen');
CREATE TYPE estado_conexion AS ENUM ('online', 'offline');
CREATE TYPE nivel_alarma   AS ENUM ('normal', 'aviso', 'alerta', 'critico');
CREATE TYPE origen_confirm AS ENUM ('boton', 'dashboard');

-- ---------- Tablas ----------
CREATE TABLE dispositivos (
    id               VARCHAR(30) PRIMARY KEY,           -- p. ej. esp32_01
    ubicacion        VARCHAR(100) NOT NULL,
    modo             modo_operacion NOT NULL DEFAULT 'clase',
    estado           estado_conexion NOT NULL DEFAULT 'offline',
    ultima_conexion  TIMESTAMPTZ
);

CREATE TABLE lecturas (
    id              BIGSERIAL PRIMARY KEY,
    dispositivo_id  VARCHAR(30) NOT NULL REFERENCES dispositivos(id) ON DELETE CASCADE,
    fecha_hora      TIMESTAMPTZ NOT NULL DEFAULT now(),
    db_promedio     NUMERIC(5,1) NOT NULL CHECK (db_promedio BETWEEN 0 AND 140),
    db_maximo       NUMERIC(5,1) NOT NULL CHECK (db_maximo BETWEEN 0 AND 140),
    voz_detectada   BOOLEAN NOT NULL DEFAULT FALSE,
    estado_alarma   nivel_alarma NOT NULL DEFAULT 'normal',
    CHECK (db_maximo >= db_promedio)
);

CREATE TABLE eventos (
    id               BIGSERIAL PRIMARY KEY,
    dispositivo_id   VARCHAR(30) NOT NULL REFERENCES dispositivos(id) ON DELETE CASCADE,
    fecha_hora       TIMESTAMPTZ NOT NULL DEFAULT now(),
    nivel            nivel_alarma NOT NULL CHECK (nivel <> 'normal'),
    db               NUMERIC(5,1) NOT NULL,
    modo             modo_operacion NOT NULL,
    confirmada       BOOLEAN NOT NULL DEFAULT FALSE,
    confirmada_por   origen_confirm,
    CHECK (confirmada = (confirmada_por IS NOT NULL))
);

CREATE TABLE usuarios (
    id               SERIAL PRIMARY KEY,
    nombre_usuario   VARCHAR(50) UNIQUE NOT NULL,
    contrasena_hash  TEXT NOT NULL                       -- nunca en texto plano
);

CREATE TABLE comandos (
    id              BIGSERIAL PRIMARY KEY,
    dispositivo_id  VARCHAR(30) NOT NULL REFERENCES dispositivos(id) ON DELETE CASCADE,
    fecha_hora      TIMESTAMPTZ NOT NULL DEFAULT now(),
    tipo            VARCHAR(30) NOT NULL
                    CHECK (tipo IN ('cambiar_modo','cambiar_umbral','confirmar','silenciar','armar','desarmar')),
    valor           VARCHAR(50),
    usuario_id      INTEGER REFERENCES usuarios(id)
);

-- Índices para el historial del dashboard
CREATE INDEX idx_lecturas_disp_fecha ON lecturas (dispositivo_id, fecha_hora DESC);
CREATE INDEX idx_eventos_disp_fecha  ON eventos  (dispositivo_id, fecha_hora DESC);

-- ---------- Datos de prueba ----------
INSERT INTO dispositivos (id, ubicacion, modo, estado, ultima_conexion) VALUES
('esp32_01', 'Aula 3-201', 'clase', 'online', '2026-11-25 17:56:00-05');

-- Usuario de prueba: admin / admin123 (hash bcrypt con pgcrypto)
CREATE EXTENSION IF NOT EXISTS pgcrypto;
INSERT INTO usuarios (nombre_usuario, contrasena_hash) VALUES
('admin', crypt('admin123', gen_salt('bf')));

-- Escenarios de la simulación: silencio, voz, ruido fuerte y recuperación
INSERT INTO lecturas (dispositivo_id, fecha_hora, db_promedio, db_maximo, voz_detectada, estado_alarma) VALUES
('esp32_01', '2026-11-25 17:50:00-05', 33.6, 36.0, FALSE, 'normal'),
('esp32_01', '2026-11-25 17:50:02-05', 34.1, 37.2, FALSE, 'normal'),
('esp32_01', '2026-11-25 17:52:00-05', 58.4, 63.0, TRUE,  'normal'),
('esp32_01', '2026-11-25 17:52:02-05', 62.3, 66.1, TRUE,  'aviso'),
('esp32_01', '2026-11-25 17:54:00-05', 74.6, 79.8, TRUE,  'alerta'),
('esp32_01', '2026-11-25 17:55:00-05', 97.1, 99.4, TRUE,  'critico'),
('esp32_01', '2026-11-25 17:55:02-05', 97.4, 99.0, TRUE,  'critico'),
('esp32_01', '2026-11-25 17:56:00-05', 33.6, 35.5, FALSE, 'normal');

INSERT INTO eventos (dispositivo_id, fecha_hora, nivel, db, modo, confirmada, confirmada_por) VALUES
('esp32_01', '2026-11-25 17:52:02-05', 'aviso',   62.3, 'clase', FALSE, NULL),
('esp32_01', '2026-11-25 17:54:00-05', 'alerta',  74.6, 'clase', TRUE,  'boton'),
('esp32_01', '2026-11-25 17:55:00-05', 'critico', 97.4, 'clase', TRUE,  'dashboard');

INSERT INTO comandos (dispositivo_id, fecha_hora, tipo, valor, usuario_id) VALUES
('esp32_01', '2026-11-25 17:55:10-05', 'confirmar',     NULL,     1),
('esp32_01', '2026-11-25 17:58:00-05', 'cambiar_modo',  'examen', 1),
('esp32_01', '2026-11-25 17:58:05-05', 'cambiar_umbral','aviso=45', 1);

-- ---------- Vista para el dashboard ----------
CREATE VIEW v_historial_eventos AS
SELECT e.fecha_hora, d.ubicacion, e.nivel, e.db, e.modo,
       e.confirmada, e.confirmada_por
FROM eventos e JOIN dispositivos d ON d.id = e.dispositivo_id
ORDER BY e.fecha_hora DESC;
