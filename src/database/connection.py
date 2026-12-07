"""Database connection and session management."""

import json
import os
import logging
import re
import threading
import uuid as uuid_mod
from typing import Generator

from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel, Session, create_engine

logger = logging.getLogger(__name__)

# Default to local SQLite file in data directory
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///data/database.db")

# Create engine with SQLite-specific settings.
#
# Usamos NullPool: cada Session() abre una conexión SQLite nueva al
# archivo y la cierra al salir. Esto evita un bug observado en el
# entorno Streamlit donde el pool default mantiene conexiones con
# transacciones de lectura abiertas que bloquean el flush a disco
# de los commits hechos en otras sesiones, generando lecturas stale
# aún después de session.commit() y engine.dispose() explícitos.
# Para SQLite + Streamlit el costo de abrir/cerrar conexión por
# request es despreciable.
engine = create_engine(
    DATABASE_URL,
    echo=False,  # Set to True for SQL debugging
    poolclass=NullPool,
    connect_args={"check_same_thread": False},  # Needed for SQLite + Streamlit
)


def get_engine():
    """Get the database engine instance."""
    return engine


def _run_migrations(eng):
    """Run ALTER TABLE migrations for columns added after initial schema creation.

    SQLModel.metadata.create_all() only creates new tables; it does NOT add
    columns to existing tables.  This function handles that gap for SQLite.
    Each migration is idempotent — it silently skips if the column already exists.
    """
    migrations = [
        "ALTER TABLE carreras ADD COLUMN dicta_recursado BOOLEAN DEFAULT 1",
        "ALTER TABLE materias ADD COLUMN virtual BOOLEAN DEFAULT 0",
        "ALTER TABLE dictados ADD COLUMN virtual BOOLEAN DEFAULT 0",
        "ALTER TABLE schedule_entries ADD COLUMN tipo_clase VARCHAR DEFAULT NULL",
        "ALTER TABLE horarios ADD COLUMN tipo_clase VARCHAR DEFAULT NULL",
        "ALTER TABLE clases ADD COLUMN tipo_clase VARCHAR DEFAULT NULL",
        "ALTER TABLE materias ADD COLUMN horas_teoria REAL DEFAULT NULL",
        "ALTER TABLE materias ADD COLUMN horas_laboratorio REAL DEFAULT NULL",
        "ALTER TABLE schedule_validations ADD COLUMN dictado_count_at_validation INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE schedule_validations ADD COLUMN n_conflictos_horarios INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE schedule_validations ADD COLUMN excluir_virtuales_optativas BOOLEAN NOT NULL DEFAULT 0",
        # B.2.1: el toggle paso a ser solo optativas (las virtuales si cuentan
        # para cobertura/conflictos). La columna nueva convive con la vieja
        # para no perder snapshots historicos; la lectura usa la nueva.
        "ALTER TABLE schedule_validations ADD COLUMN excluir_optativas BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE plan_validations ADD COLUMN excluir_optativas BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE materias ADD COLUMN dicta_recursado BOOLEAN DEFAULT NULL",
        "ALTER TABLE comisiones ADD COLUMN coef_asignacion REAL NOT NULL DEFAULT 1.0",
        "ALTER TABLE planificaciones_cursada ADD COLUMN forecast_metodo_default VARCHAR NOT NULL DEFAULT 'media_movil'",
        "DROP TABLE IF EXISTS inscripcion_forecasts",
        # Override manual del valor de forecast por (plan, materia, cuatri).
        # Si esta seteado, fuerza el valor de inscriptos esperados,
        # sobreescribiendo cualquier resultado del forecast historico.
        "ALTER TABLE materia_forecast_config ADD COLUMN valor_override REAL DEFAULT NULL",
        # LP asignacion de aulas: flag para distinguir asignaciones
        # manuales (las del usuario) de las del LP. El re-run respeta las
        # manuales por default.
        "ALTER TABLE clases ADD COLUMN aula_asignada_manualmente BOOLEAN NOT NULL DEFAULT 0",
        # Override manual de `activo` en dictados: None = usar regla,
        # True/False = forzar manualmente. Lo respeta `recompute_activo_for_ciclo`
        # por default. Permite desactivar materias "comodín" sin que la
        # próxima recalculación las vuelva a activar.
        "ALTER TABLE dictados ADD COLUMN activo_override_manual BOOLEAN DEFAULT NULL",
        # Sede como entidad propia + IDs de aulas a UUID. Las columnas se
        # agregan acá; el remap de datos lo hace `_migrate_aulas_sede_y_uuid`.
        # Nota: aulas.sede (string legacy) se conserva pero el modelo no la
        # mapea más; se limpiará en una recreación posterior de la tabla.
        "ALTER TABLE aulas ADD COLUMN sede_id VARCHAR DEFAULT NULL",
        "ALTER TABLE aulas ADD COLUMN codigo_aula VARCHAR DEFAULT NULL",
        # LP asigna ahora al PATRON (HorarioDB) en vez de a cada
        # ClaseDB. Las clases heredan el aula del patron al generarse.
        "ALTER TABLE horarios ADD COLUMN aula_id VARCHAR DEFAULT NULL",
        # Flag "aula asignada manualmente" a nivel patrón. Se agrega
        # como sucesor del flag equivalente en ClaseDB (que quedó
        # deprecado con la desactivación de las clases puntuales).
        # Default 0 → todas las asignaciones existentes cuentan como
        # del asignador; el usuario marca las manuales editando desde
        # el diálogo de reasignación.
        "ALTER TABLE horarios ADD COLUMN aula_asignada_manualmente BOOLEAN NOT NULL DEFAULT 0",
        # Contador de horarios cuya asignación de aula cambió en una
        # corrida del LP. Reemplaza a ``n_clases_actualizadas`` como
        # métrica user-facing (ese campo contaba filas ``ClaseDB``, el
        # cache técnico deprecado, y podía dar 0 aunque el patrón
        # hubiera cambiado). Default 0 en runs históricos.
        "ALTER TABLE lp_runs ADD COLUMN n_horarios_reasignados INTEGER NOT NULL DEFAULT 0",
        # Restriccion de sede por carrera (R8):
        # - es_default_comunes en sedes: marca la sede a la que se
        #   mandan las materias comunes (>=2 carreras). Como mucho una
        #   sede tiene este flag activado a la vez (lo asegura el
        #   service layer).
        # - tabla carrera_sede: M:N entre carreras y sedes habilitadas
        #   para sus materias exclusivas.
        "ALTER TABLE sedes ADD COLUMN es_default_comunes BOOLEAN NOT NULL DEFAULT 0",
        "CREATE INDEX IF NOT EXISTS ix_sedes_es_default_comunes ON sedes (es_default_comunes)",
        # Override de virtualidad a nivel horario. None=heredar dictado,
        # True/False=forzar. Ver `resolve_virtual`.
        "ALTER TABLE horarios ADD COLUMN virtual BOOLEAN DEFAULT NULL",
        # Idem para las entries del cronograma. El flag se propaga a
        # HorarioDB.virtual al generar el plan.
        "ALTER TABLE schedule_entries ADD COLUMN virtual BOOLEAN DEFAULT NULL",
        # Carrera para la que se organizó la comisión (RF-LP-15). Nació
        # como override de la sede admisible del LP y hoy es sólo una
        # etiqueta visual (ver ComisionDB). Vive a nivel COMISIÓN, no en
        # HorarioDB ni ScheduleEntryDB.
        "ALTER TABLE comisiones ADD COLUMN carrera_asignada VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_comisiones_carrera_asignada ON comisiones (carrera_asignada)",
        # Comisión "template" de un cronograma. Convive con
        # plan_cursada_id (XOR validado a nivel service).
        "ALTER TABLE comisiones ADD COLUMN schedule_id VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_comisiones_schedule_id ON comisiones (schedule_id)",
        # FK de entries a la comisión template (reemplaza al campo int
        # `comision` que era identificador de facto).
        "ALTER TABLE schedule_entries ADD COLUMN comision_id VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_schedule_entries_comision_id ON schedule_entries (comision_id)",
        # Grupo de materias (partición estricta). La asignación de
        # sedes admisibles del LP pasa a resolverse por grupo. La
        # columna se llena en `_migrate_grupos_materia` al final del
        # arranque; queda nullable a nivel schema porque SQLite no
        # permite ADD COLUMN NOT NULL con FK. La validación de
        # "siempre asignada" se hace en service layer.
        "ALTER TABLE materias ADD COLUMN grupo_id VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_materias_grupo_id ON materias (grupo_id)",
        # Rediseño 2026-09-09: cada grupo declara AMBAS configuraciones
        # (set DURO y lista BLANDA). El modo por-grupo se elige en el
        # panel del asignador. Ver `_migrate_grupo_materia_schema_v2`.
        "ALTER TABLE grupo_materia_sede ADD COLUMN tipo VARCHAR DEFAULT 'DURO'",
        # Plan de carrera activo — bandera para elegir la versión
        # vigente de un plan por carrera. Se llena a False para todos
        # los planes existentes; el usuario marca cuál es activo.
        "ALTER TABLE plan_carrera_version ADD COLUMN active BOOLEAN NOT NULL DEFAULT 0",
        "CREATE INDEX IF NOT EXISTS ix_plan_carrera_version_active ON plan_carrera_version (active)",
        # Descripción libre del grupo de materias (2026-09-10).
        # Se llena vacío ("") para todos los grupos existentes; el
        # usuario la edita desde la UI. Sirve para documentar el
        # criterio: por qué existe el grupo, cuándo agregarle o
        # sacarle materias, etc.
        "ALTER TABLE grupo_materia ADD COLUMN descripcion VARCHAR NOT NULL DEFAULT ''",
        # Flags que gobiernan qué ejes chequea el chequeo de
        # consistencia por grupo (2026-09-10). Por default los 3
        # activados (comportamiento previo del chequeo, más
        # estricto). El usuario puede apagarlos desde la UI para
        # relajar el chequeo eje-por-eje.
        "ALTER TABLE grupo_materia ADD COLUMN chequear_pertenencia_asociadas BOOLEAN NOT NULL DEFAULT 1",
        "ALTER TABLE grupo_materia ADD COLUMN chequear_exclusividad_no_asociadas BOOLEAN NOT NULL DEFAULT 1",
        "ALTER TABLE grupo_materia ADD COLUMN chequear_completitud BOOLEAN NOT NULL DEFAULT 1",
        # Hash de contenido del snapshot de validacion (Fase A del rediseño
        # cronograma-cronogramas). Reemplaza a la staleness basada solo en
        # counts, que no detectaba cambios de contenido con mismo count
        # (ej: mover una clase de lunes a martes). Vacío en snapshots
        # historicos → is_validation_stale cae a la comparacion de counts.
        "ALTER TABLE schedule_validations ADD COLUMN content_hash VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE plan_validations ADD COLUMN content_hash VARCHAR NOT NULL DEFAULT ''",
        # Chequeo de camino de cursada para el cronograma (Fase B del
        # rediseño 2026-09-15). Cuenta bloqueos R11-camino-cronograma;
        # detalle estructurado en `details_json["camino_bloqueos"]`.
        "ALTER TABLE schedule_validations ADD COLUMN n_camino_bloqueos INTEGER NOT NULL DEFAULT 0",
        # Auditoria minima de inscripciones (Fase E2 del rediseño
        # 2026-09-15). `updated_at` timestamp de ultimo touch; `origen`
        # canal ('manual' | 'importado' | 'override'). NULL en filas
        # historicas — los services nuevos las populan siempre.
        "ALTER TABLE inscripciones_historicas ADD COLUMN updated_at TIMESTAMP DEFAULT NULL",
        "ALTER TABLE inscripciones_historicas ADD COLUMN origen VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_inscripciones_historicas_origen ON inscripciones_historicas (origen)",
        # Schedule sombra para el preview del importer (Fase G del
        # rediseño 2026-09-15). Flag `es_shadow_import` + FK autoreferencial
        # a schedule destino. Cronogramas normales tienen ambos NULL.
        "ALTER TABLE schedules ADD COLUMN es_shadow_import BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE schedules ADD COLUMN shadow_target_schedule_id VARCHAR DEFAULT NULL",
        "CREATE INDEX IF NOT EXISTS ix_schedules_es_shadow_import ON schedules (es_shadow_import)",
        "CREATE INDEX IF NOT EXISTS ix_schedules_shadow_target ON schedules (shadow_target_schedule_id)",
        # Horarios que no respetan `ConfiguracionHoraria` (Fase H.1
        # del rediseño 2026-09-15). Detalle en
        # `details_json["horarios_fuera_config"]`. Warning, no
        # bloqueante.
        "ALTER TABLE schedule_validations ADD COLUMN n_horarios_fuera_config INTEGER NOT NULL DEFAULT 0",
        # Aulas desactivadas (2026-10-02): el asignador no las usa, pero
        # se conservan para los planes que ya las tienen asignadas.
        "ALTER TABLE aulas ADD COLUMN activa BOOLEAN NOT NULL DEFAULT 1",
        # Horario operativo por sede (2026-10-02): vacío = sin restricción.
        "ALTER TABLE sedes ADD COLUMN hora_apertura TIME DEFAULT NULL",
        "ALTER TABLE sedes ADD COLUMN hora_cierre TIME DEFAULT NULL",
    ]
    with eng.connect() as conn:
        for sql in migrations:
            try:
                conn.exec_driver_sql(sql)
                conn.commit()
            except Exception:
                # Column already exists — safe to ignore
                conn.rollback()

    # Data migration (una vez): horas_teoria/horas_laboratorio desde horas_semanales.
    _migrate_horas_teoria_desde_semanales(eng)

    # Data migration: DictadoDB.virtual paso a Optional[bool] con
    # semantica "None = heredar de materia". Los dictados cuyo `virtual`
    # coincide con el de la materia se pasan a NULL (heredan). Los que
    # difieren se conservan (override real del usuario). Solo aplica una
    # vez: en corridas siguientes las filas migradas ya son NULL y no
    # entran al UPDATE.
    _migrate_dictado_virtual_a_nullable(eng)

    # Data migration: eliminar `DictadoDB.activo` y
    # `activo_override_manual`. Semantica nueva: un dictado existe → se
    # dicta. No existe → no se dicta. Los inactivos se borran; sus
    # clases huerfanas quedan con `dictado_id=NULL` (columna Optional).
    _migrate_dictado_drop_activo(eng)

    # NOTA: aca antes habia una "data migration" que ejecutaba en CADA
    # arranque (y por lo tanto en cada rerun de Streamlit):
    #   UPDATE schedule_entries SET tipo_clase = NULL WHERE tipo_clase = 'teorica'
    #   UPDATE horarios          SET tipo_clase = NULL WHERE tipo_clase = 'teorica'
    #   UPDATE clases            SET tipo_clase = NULL WHERE tipo_clase = 'teorica'
    # Esa migracion era one-shot para limpiar un DEFAULT='teorica' de una
    # migracion ALTER TABLE vieja. El problema: como se ejecuta en CADA
    # init_db(), pisaba CUALQUIER tipo_clase='teorica' seteado a mano por
    # el operador (ej. via la accion "Auto-completar tipo de horarios"
    # del panel del plan), volviendolos a NULL en el siguiente rerun de
    # la pagina. Removida.

    # Migration: make schedules.ciclo_id nullable (SQLite requires table recreation)
    _migrate_schedules_nullable_ciclo(eng)

    # Migration: make materia_forecast_config.metodo nullable (para
    # poder tener filas con solo valor_override sin metodo override).
    _migrate_forecast_config_metodo_nullable(eng)

    # Migration: extraer Sede como entidad propia y migrar IDs de Aulas a UUID.
    # Idempotente: detecta filas ya migradas (id con shape de UUID y sede_id no NULL).
    _migrate_aulas_sede_y_uuid(eng)

    # Recrear `aulas` para eliminar la columna legacy `sede` (string) y
    # aplicar UNIQUE en codigo_aula. Solo actúa si `aulas` aún tiene esa
    # columna (DBs legacy); en DBs nuevas no hace nada.
    _migrate_aulas_drop_legacy_sede(eng)

    # Migración para convertir ScheduleEntryDB.comision (int, de facto
    # identifier por índice) en ScheduleEntryDB.comision_id (FK a
    # ComisionDB, entidad real). Crea una ComisionDB con
    # schedule_id + numero por cada tupla (schedule, materia, comision)
    # distinta, y reasigna los entries por FK. Idempotente.
    _migrate_schedule_entries_a_comision_id(eng)

    # Migración legacy: si quedan columnas `carrera_asignada` en
    # `horarios` o `schedule_entries` de un intento previo del
    # refactor, mudar los valores a `ComisionDB.carrera_asignada` y
    # eliminar las columnas de las tablas.
    _migrate_horario_entries_drop_carrera_asignada(eng)

    # Eliminar `PlanificacionCursadaDB.activo`: quedaba de cuando existía
    # el concepto de "plan activo del ciclo" que definía el patrón usado
    # para generar clases puntuales. Con clases puntuales deprecadas, el
    # flag no cumple ningún rol funcional. Migración idempotente.
    _migrate_planificacion_cursada_drop_activo(eng)

    # Bootstrap de grupos de materias: crea los grupos base (F, FB, FI,
    # CE, Específicas de <Carrera>, Sin clasificar) y asigna cada
    # materia al grupo que corresponda por prefijo o por carrera única.
    # Reemplaza a `CarreraSedeDB` + `SedeDB.es_default_comunes` en la
    # resolución de sedes admisibles del LP (R8/R10). Idempotente.
    _migrate_grupos_materia(eng)

    # Rediseño schema grupos (2026-09-09): cada grupo declara AMBAS
    # configuraciones (set DURO y lista BLANDA); el modo por-grupo se
    # elige en el panel del asignador. La migración:
    #  - Baja la columna `modo` de `grupo_materia` (SQLite requiere
    #    recreación de tabla).
    #  - Auto-asocia grupos "Específicas de <Carrera>" a la carrera
    #    correspondiente en la nueva tabla `grupo_materia_carrera`.
    _migrate_grupo_materia_schema_v2(eng)

    # Fix 2026-09-10: en bases creadas antes del rediseño la PK de
    # `grupo_materia_sede` era (grupo_id, sede_id). Cambiarla a
    # (grupo_id, sede_id, tipo) requiere recrear la tabla porque
    # SQLite no permite ALTER PRIMARY KEY. Idempotente: sólo actúa
    # si detecta la PK vieja.
    _migrate_grupo_materia_sede_pk(eng)
    # D-061/D-065: el modo DURO/BLANDO pasa a ser un campo de cada grupo,
    # con los valores del informe de fábrica. De una vez por base.
    _migrate_modos_de_fabrica(eng)
    # 2026-10-01: renumeración correlativa de las restricciones del LP
    # (R1–R12) en corridas y validaciones guardadas. Una sola vez.
    _migrate_codigos_restricciones(eng)


def _migracion_aplicada(conn, nombre: str) -> bool:
    """¿Ya corrió la migración de datos ``nombre``? Crea el registro
    ``migraciones_de_datos`` si no existe. Para las migraciones que NO
    pueden repetirse en cada arranque porque deshacerían cambios del
    usuario (D-034)."""
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS migraciones_de_datos ("
        "nombre VARCHAR PRIMARY KEY, aplicada_en VARCHAR NOT NULL)"
    )
    return conn.exec_driver_sql(
        "SELECT 1 FROM migraciones_de_datos WHERE nombre = ?", (nombre,)
    ).fetchone() is not None


def _marcar_migracion(conn, nombre: str) -> None:
    """Registra la migración de datos ``nombre`` como aplicada (idempotente).
    No hace commit: lo hace quien la llama junto con sus cambios."""
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS migraciones_de_datos ("
        "nombre VARCHAR PRIMARY KEY, aplicada_en VARCHAR NOT NULL)"
    )
    conn.exec_driver_sql(
        "INSERT OR IGNORE INTO migraciones_de_datos (nombre, aplicada_en) "
        "VALUES (?, datetime('now'))",
        (nombre,),
    )


def _migrate_horas_teoria_desde_semanales(eng):
    """Completa ``horas_teoria`` (= ``horas_semanales``) y pone
    ``horas_laboratorio`` en 0 en las materias legadas que sólo tenían horas
    semanales. UNA SOLA VEZ: antes corría en cada arranque y, si el usuario
    dejaba la teoría vacía con horas semanales cargadas, la volvía a llenar y
    borraba las horas de laboratorio."""
    nombre = "horas_teoria_desde_semanales"
    with eng.connect() as conn:
        if _migracion_aplicada(conn, nombre):
            return
        conn.exec_driver_sql(
            "UPDATE materias SET horas_teoria = horas_semanales, horas_laboratorio = 0 "
            "WHERE horas_teoria IS NULL AND horas_semanales IS NOT NULL"
        )
        _marcar_migracion(conn, nombre)
        conn.commit()


def _migrate_schedules_nullable_ciclo(eng):
    """Recreate schedules table so ciclo_id allows NULL.

    SQLite no soporta ALTER COLUMN.  Verificamos con PRAGMA table_info si
    ciclo_id ya es nullable (notnull == 0).  Si ya lo es, no hacemos nada.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(schedules)").fetchall()
        if not rows:
            # Table doesn't exist yet — create_all will handle it
            return

        # PRAGMA table_info columns: (cid, name, type, notnull, dflt_value, pk)
        for row in rows:
            if row[1] == "ciclo_id":
                if row[3] == 0:
                    # Already nullable — nothing to do
                    return
                break
        else:
            # ciclo_id column not found — schema mismatch, skip
            return

        # Recreate table with nullable ciclo_id
        logger.info("Migrating schedules table: making ciclo_id nullable")
        conn.exec_driver_sql("""
            CREATE TABLE schedules_tmp (
                id VARCHAR NOT NULL PRIMARY KEY,
                ciclo_id VARCHAR,
                nombre VARCHAR NOT NULL,
                fecha_upload DATE NOT NULL,
                source_filename VARCHAR NOT NULL DEFAULT '',
                FOREIGN KEY (ciclo_id) REFERENCES ciclos (id)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO schedules_tmp (id, ciclo_id, nombre, fecha_upload, source_filename)
            SELECT id, ciclo_id, nombre, fecha_upload, source_filename FROM schedules
        """)
        conn.exec_driver_sql("DROP TABLE schedules")
        conn.exec_driver_sql("ALTER TABLE schedules_tmp RENAME TO schedules")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_schedules_ciclo_id ON schedules (ciclo_id)")
        conn.commit()
        logger.info("Migration complete: schedules.ciclo_id is now nullable")


def _migrate_forecast_config_metodo_nullable(eng):
    """Recreate materia_forecast_config para que `metodo` permita NULL.

    El modelo ahora soporta filas con solo `valor_override` (sin metodo
    override). Para eso `metodo` debe ser nullable. SQLite no soporta
    ALTER COLUMN, asi que recreamos la tabla preservando los datos.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql(
            "PRAGMA table_info(materia_forecast_config)"
        ).fetchall()
        if not rows:
            return  # Tabla no existe aun; create_all la hara con el modelo nuevo

        # PRAGMA table_info: (cid, name, type, notnull, dflt_value, pk)
        for row in rows:
            if row[1] == "metodo":
                if row[3] == 0:
                    return  # ya nullable
                break
        else:
            return  # columna metodo no existe (raro)

        logger.info(
            "Migrating materia_forecast_config: making metodo nullable"
        )
        conn.exec_driver_sql("""
            CREATE TABLE materia_forecast_config_tmp (
                plan_cursada_id VARCHAR NOT NULL,
                materia_codigo VARCHAR NOT NULL,
                cuatrimestre VARCHAR NOT NULL,
                metodo VARCHAR,
                valor_override REAL,
                PRIMARY KEY (plan_cursada_id, materia_codigo, cuatrimestre),
                FOREIGN KEY (plan_cursada_id) REFERENCES planificaciones_cursada (id),
                FOREIGN KEY (materia_codigo) REFERENCES materias (codigo)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO materia_forecast_config_tmp (
                plan_cursada_id, materia_codigo, cuatrimestre,
                metodo, valor_override
            )
            SELECT plan_cursada_id, materia_codigo, cuatrimestre,
                   metodo, valor_override
            FROM materia_forecast_config
        """)
        conn.exec_driver_sql("DROP TABLE materia_forecast_config")
        conn.exec_driver_sql(
            "ALTER TABLE materia_forecast_config_tmp "
            "RENAME TO materia_forecast_config"
        )
        conn.commit()


_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _migrate_aulas_sede_y_uuid(eng):
    """Migrar Sede a entidad y reasignar IDs de Aulas a UUID.

    Pasos:
    1. Crear `SedeDB` por cada distinct `aulas.sede` (legacy string).
    2. Llenar `aulas.sede_id` desde el string legacy.
    3. Llenar `aulas.codigo_aula = aulas.id` (preserva display).
    4. Para cada aula con id no-UUID, generar UUID y remapear FKs:
       - `clases.aula_id`
       - `materia_laboratorio.aula_id`
       - `lp_runs.details_json` (JSON con lista de horarios; cada item
         puede tener `aula_id`).

    Idempotencia: si ya existe `sede_id` no NULL en todas las filas y
    todos los `aulas.id` son UUID, no hay nada que hacer.
    """
    with eng.connect() as conn:
        # ¿Existe la tabla aulas? (en DB nueva, create_all la habrá creado
        # con el schema nuevo; no hay nada legacy para migrar.)
        rows = conn.exec_driver_sql("PRAGMA table_info(aulas)").fetchall()
        if not rows:
            return

        col_names = {r[1] for r in rows}
        if "sede" not in col_names:
            # DB ya creada con el schema nuevo (sin columna legacy `sede`).
            # Solo verificamos que haya al menos una sede default si las
            # tablas están vacías.
            _seed_default_sede_if_empty(conn)
            return

        # Hay columna legacy `sede`. Verificar si la migración ya corrió.
        aulas = conn.exec_driver_sql(
            "SELECT id, sede, sede_id, codigo_aula FROM aulas"
        ).fetchall()

        # Caso 1: tabla vacía. Solo sembrar sede default si no existe.
        if not aulas:
            _seed_default_sede_if_empty(conn)
            return

        ya_migradas = all(
            (row[2] is not None and row[3] is not None and _UUID_RE.match(row[0]))
            for row in aulas
        )
        if ya_migradas:
            return

        logger.info("Migrating aulas: extracting Sede entity and converting IDs to UUID")

        # 1. Sedes únicas a partir del string legacy.
        sedes_unicas = sorted({(row[1] or "Sin sede") for row in aulas})
        sede_nombre_to_id: dict[str, str] = {}
        for nombre in sedes_unicas:
            existing = conn.exec_driver_sql(
                "SELECT id FROM sedes WHERE nombre = ?", (nombre,)
            ).fetchone()
            if existing:
                sede_nombre_to_id[nombre] = existing[0]
                continue
            sede_id = str(uuid_mod.uuid4())
            conn.exec_driver_sql(
                "INSERT INTO sedes (id, nombre, es_default_comunes) VALUES (?, ?, 0)",
                (sede_id, nombre),
            )
            sede_nombre_to_id[nombre] = sede_id

        # 2 + 3. Setear sede_id y codigo_aula. 4. Remapear ids no-UUID.
        id_remap: dict[str, str] = {}
        for old_id, sede_legacy, sede_id_actual, codigo_actual in aulas:
            sede_nombre = sede_legacy or "Sin sede"
            sede_id = sede_id_actual or sede_nombre_to_id[sede_nombre]
            codigo_aula = codigo_actual or old_id

            new_id = old_id if _UUID_RE.match(old_id) else str(uuid_mod.uuid4())
            if new_id != old_id:
                id_remap[old_id] = new_id

            conn.exec_driver_sql(
                "UPDATE aulas SET id = ?, sede_id = ?, codigo_aula = ? WHERE id = ?",
                (new_id, sede_id, codigo_aula, old_id),
            )

        # Remap de FKs que apuntan a aulas.id.
        for old_id, new_id in id_remap.items():
            conn.exec_driver_sql(
                "UPDATE clases SET aula_id = ? WHERE aula_id = ?",
                (new_id, old_id),
            )
            # materia_laboratorio: PK compuesta (materia_codigo, aula_id).
            # Como remapeamos a un id distinto, no debería haber colisiones
            # (los UUIDs nuevos son únicos por aula).
            conn.exec_driver_sql(
                "UPDATE materia_laboratorio SET aula_id = ? WHERE aula_id = ?",
                (new_id, old_id),
            )

        # Remap dentro de lp_runs.details_json (snapshots históricos).
        if id_remap:
            lp_rows = conn.exec_driver_sql(
                "SELECT id, details_json FROM lp_runs"
            ).fetchall()
            for run_id, details_raw in lp_rows:
                if not details_raw:
                    continue
                try:
                    details = json.loads(details_raw)
                except (json.JSONDecodeError, TypeError):
                    logger.warning(
                        "lp_runs.id=%s: details_json no se pudo parsear, "
                        "se deja como está (snapshot histórico).",
                        run_id,
                    )
                    continue
                changed = False
                for h in details.get("horarios", []) or []:
                    aid = h.get("aula_id")
                    if aid and aid in id_remap:
                        h["aula_id"] = id_remap[aid]
                        changed = True
                if changed:
                    conn.exec_driver_sql(
                        "UPDATE lp_runs SET details_json = ? WHERE id = ?",
                        (json.dumps(details), run_id),
                    )

        # Hay sedes (las del string legacy): la semilla "Pellegrini" ya no
        # corresponde, ni siquiera si el usuario las borra después.
        _marcar_migracion(conn, "sede_por_defecto")
        conn.commit()
        logger.info(
            "Migration complete: %d sede(s), %d id(s) remapeados a UUID",
            len(sedes_unicas), len(id_remap),
        )


def _migrate_aulas_drop_legacy_sede(eng):
    """Recrear `aulas` para eliminar columna legacy `sede` y aplicar
    UNIQUE en codigo_aula.

    SQLite no soporta DROP COLUMN ni ADD UNIQUE — hay que recrear. Solo
    actúa si la columna `sede` aún existe (DBs migradas desde versión
    vieja). En DBs nuevas, `create_all` ya creó la tabla con el schema
    correcto y esto es no-op.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(aulas)").fetchall()
        if not rows:
            return
        col_names = {r[1] for r in rows}
        if "sede" not in col_names:
            return  # Ya migrada o tabla nueva.

        logger.info(
            "Recreating aulas: dropping legacy `sede` column, "
            "enforcing UNIQUE on codigo_aula"
        )
        conn.exec_driver_sql("""
            CREATE TABLE aulas_tmp (
                id VARCHAR NOT NULL PRIMARY KEY,
                sede_id VARCHAR NOT NULL,
                codigo_aula VARCHAR NOT NULL UNIQUE,
                nombre VARCHAR NOT NULL,
                capacidad INTEGER NOT NULL,
                tipo VARCHAR NOT NULL DEFAULT 'teorica',
                descripcion VARCHAR NOT NULL DEFAULT '',
                activa BOOLEAN NOT NULL DEFAULT 1,
                FOREIGN KEY (sede_id) REFERENCES sedes (id)
            )
        """)
        # `activa` la agrega el ALTER TABLE de `_run_migrations` ANTES de
        # esta recreación: hay que copiarla, si no la recreación la borra y
        # la base de una versión antigua tarda un arranque más en estabilizarse.
        activa = "COALESCE(activa, 1)" if "activa" in col_names else "1"
        conn.exec_driver_sql(f"""
            INSERT INTO aulas_tmp
                (id, sede_id, codigo_aula, nombre, capacidad, tipo, descripcion, activa)
            SELECT id, sede_id, codigo_aula, nombre, capacidad, tipo,
                   COALESCE(descripcion, ''), {activa}
            FROM aulas
        """)
        conn.exec_driver_sql("DROP TABLE aulas")
        conn.exec_driver_sql("ALTER TABLE aulas_tmp RENAME TO aulas")
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_aulas_sede_id ON aulas (sede_id)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_aulas_codigo_aula ON aulas (codigo_aula)"
        )
        conn.commit()


def _migrate_dictado_virtual_a_nullable(eng):
    """Migra DictadoDB.virtual de NOT NULL a nullable + pasa a NULL las
    filas cuyo valor coincide con MateriaDB.virtual (heredan del padre).

    Dos pasos, ambos SÓLO al convertir el esquema viejo:
    1. Recrear la tabla si `virtual` sigue siendo NOT NULL (SQLite no
       soporta ALTER COLUMN).
    2. UPDATE de los coincidentes a NULL. En el modelo viejo `virtual` era
       una copia de la materia, no una elección del usuario.

    Con `virtual` ya nullable es no-op: un Presencial/Virtual elegido en un
    dictado se conserva aunque coincida con el de la materia (D-033 b). Antes
    el paso 2 corría en cada arranque y lo devolvía a "Heredar".
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(dictados)").fetchall()
        cols_info = {r[1]: r for r in rows}
        if "virtual" not in cols_info:
            return
        virtual_col = cols_info["virtual"]
        # PRAGMA table_info: (cid, name, type, notnull, dflt_value, pk)
        es_not_null = virtual_col[3] == 1

        # Paso 1: recrear si sigue NOT NULL.
        if es_not_null:
            logger.info(
                "Migrating dictados table: making `virtual` column nullable"
            )
            conn.exec_driver_sql("""
                CREATE TABLE dictados_tmp (
                    id VARCHAR NOT NULL PRIMARY KEY,
                    materia_codigo VARCHAR NOT NULL,
                    dictado_codigo VARCHAR NOT NULL DEFAULT '',
                    inicio_dictado DATE,
                    fin_dictado DATE,
                    activo BOOLEAN NOT NULL DEFAULT 1,
                    activo_override_manual BOOLEAN,
                    virtual BOOLEAN,
                    FOREIGN KEY (materia_codigo) REFERENCES materias (codigo)
                )
            """)
            conn.exec_driver_sql("""
                INSERT INTO dictados_tmp
                    (id, materia_codigo, dictado_codigo, inicio_dictado,
                     fin_dictado, activo, activo_override_manual, virtual)
                SELECT id, materia_codigo, dictado_codigo, inicio_dictado,
                       fin_dictado, activo, activo_override_manual, virtual
                FROM dictados
            """)
            conn.exec_driver_sql("DROP TABLE dictados")
            conn.exec_driver_sql("ALTER TABLE dictados_tmp RENAME TO dictados")
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_dictados_materia_codigo "
                "ON dictados (materia_codigo)"
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_dictados_dictado_codigo "
                "ON dictados (dictado_codigo)"
            )
            conn.commit()

            # Paso 2: pasar a NULL los que coinciden con la materia (heredan).
            result = conn.exec_driver_sql(
                "UPDATE dictados SET virtual = NULL "
                "WHERE virtual IS NOT NULL AND EXISTS ("
                "  SELECT 1 FROM materias m "
                "  WHERE m.codigo = dictados.materia_codigo "
                "    AND CAST(m.virtual AS INTEGER) = CAST(dictados.virtual AS INTEGER)"
                ")"
            )
            conn.commit()
            if result.rowcount:
                logger.info(
                    "Migration: dictado.virtual → NULL en %d filas "
                    "(coinciden con materia.virtual, heredan).",
                    result.rowcount,
                )


def _migrate_dictado_drop_activo(eng):
    """Elimina las columnas `activo` y `activo_override_manual` de la
    tabla `dictados`.

    Pasos:
    1. Detectar si la columna `activo` existe (si no, ya migro).
    2. Nullificar `clases.dictado_id` en clases cuyo dictado esta en
       `activo=False` (van a quedar huerfanas al borrar el dictado).
    3. Borrar filas con `activo=False`.
    4. Recrear tabla `dictados` sin `activo` ni `activo_override_manual`.

    Idempotente: si la columna `activo` no existe, no hace nada.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(dictados)").fetchall()
        cols = {r[1] for r in rows}
        if "activo" not in cols:
            return  # ya migrada

        logger.info(
            "Migrating dictados table: dropping `activo` and "
            "`activo_override_manual` columns"
        )

        # 2. Nullificar clases apuntando a dictados inactivos.
        n_orphans = conn.exec_driver_sql(
            "UPDATE clases SET dictado_id = NULL "
            "WHERE dictado_id IN ("
            "  SELECT id FROM dictados WHERE activo = 0"
            ")"
        ).rowcount

        # 3. Borrar dictado_ciclo entries de dictados inactivos primero
        # (evita FK dangling temporal).
        conn.exec_driver_sql(
            "DELETE FROM dictado_ciclo WHERE dictado_id IN ("
            "  SELECT id FROM dictados WHERE activo = 0"
            ")"
        )

        # 4. Borrar los dictados inactivos.
        n_deleted = conn.exec_driver_sql(
            "DELETE FROM dictados WHERE activo = 0"
        ).rowcount

        # 5. Recrear tabla sin las columnas.
        conn.exec_driver_sql("""
            CREATE TABLE dictados_tmp (
                id VARCHAR NOT NULL PRIMARY KEY,
                materia_codigo VARCHAR NOT NULL,
                dictado_codigo VARCHAR NOT NULL DEFAULT '',
                inicio_dictado DATE,
                fin_dictado DATE,
                virtual BOOLEAN,
                FOREIGN KEY (materia_codigo) REFERENCES materias (codigo)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO dictados_tmp
                (id, materia_codigo, dictado_codigo, inicio_dictado,
                 fin_dictado, virtual)
            SELECT id, materia_codigo, dictado_codigo, inicio_dictado,
                   fin_dictado, virtual
            FROM dictados
        """)
        conn.exec_driver_sql("DROP TABLE dictados")
        conn.exec_driver_sql("ALTER TABLE dictados_tmp RENAME TO dictados")
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_dictados_materia_codigo "
            "ON dictados (materia_codigo)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_dictados_dictado_codigo "
            "ON dictados (dictado_codigo)"
        )
        conn.commit()
        logger.info(
            "Migration complete: dropped `activo` and "
            "`activo_override_manual`. Deleted %d inactive dictados, "
            "nullified %d orphan classes.",
            n_deleted, n_orphans,
        )


def _migrate_schedule_entries_a_comision_id(eng):
    """Convierte `schedule_entries.comision` (int) en `comision_id`
    (FK a `comisiones.id`).

    Pasos:
    1. Chequear si la columna vieja `comision` existe. Si no, no-op.
    2. Por cada tupla (schedule_id, codigo_materia, comision) distinta
       con `comision > 0`, crear una `ComisionDB` con:
       - schedule_id=schedule_id
       - materia_codigo=codigo_materia
       - numero=comision
       - nombre="Comisión {N}"
       - cupo=materia.cupo o 30 (fallback)
       - plan_cursada_id=NULL (es comisión de cronograma)
    3. Setear `schedule_entries.comision_id` con el id de la comisión
       creada. Entries con comision=0 o NULL quedan con comision_id=NULL
       (huérfanos, se reasignan manualmente).
    4. Recrear la tabla `schedule_entries` sin la columna `comision`.

    Idempotente: si la columna ya no existe, no hace nada.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql(
            "PRAGMA table_info(schedule_entries)"
        ).fetchall()
        cols = {r[1] for r in rows}
        if "comision" not in cols:
            return
        if "comision_id" not in cols:
            # ALTER TABLE lo debería haber agregado antes.
            return

        logger.info(
            "Migrating schedule_entries: replacing int `comision` "
            "with FK `comision_id` to ComisionDB"
        )

        # Chequeo defensivo: si comision_id ya está poblado en algunas
        # filas, saltear la creación de esas comisiones (ya se corrió
        # parcialmente). En corridas normales debería estar todo NULL.
        distinct_rows = conn.exec_driver_sql("""
            SELECT DISTINCT schedule_id, codigo_materia, comision
            FROM schedule_entries
            WHERE comision IS NOT NULL AND comision > 0
        """).fetchall()

        n_created = 0
        for sched_id, mat_codigo, com_num in distinct_rows:
            # ¿Ya existe una comisión matching (por algún motivo)?
            existente = conn.exec_driver_sql(
                "SELECT id FROM comisiones "
                "WHERE schedule_id = ? AND materia_codigo = ? "
                "AND numero = ? LIMIT 1",
                (sched_id, mat_codigo, com_num),
            ).fetchone()
            if existente:
                com_id = existente[0]
            else:
                # Cupo default: leer de la materia si tiene, sino 30.
                mat_cupo_row = conn.exec_driver_sql(
                    "SELECT cupo FROM materias WHERE codigo = ?",
                    (mat_codigo,),
                ).fetchone()
                cupo_val = int(mat_cupo_row[0]) if (mat_cupo_row and mat_cupo_row[0]) else 30
                com_id = str(uuid_mod.uuid4())
                conn.exec_driver_sql(
                    "INSERT INTO comisiones "
                    "(id, materia_codigo, schedule_id, comision_key, "
                    "nombre, numero, cupo, descripcion, coef_asignacion) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        com_id, mat_codigo, sched_id,
                        f"{mat_codigo}-{com_num:03d}",
                        f"Comisión {com_num}", com_num, cupo_val, "", 1.0,
                    ),
                )
                n_created += 1

            # Setear comision_id en los entries que apuntan a esta
            # tupla y no lo tienen ya seteado.
            conn.exec_driver_sql(
                "UPDATE schedule_entries SET comision_id = ? "
                "WHERE schedule_id = ? AND codigo_materia = ? "
                "AND comision = ? AND comision_id IS NULL",
                (com_id, sched_id, mat_codigo, com_num),
            )

        conn.commit()
        logger.info(
            "Migration: created %d ComisionDB from schedule entries",
            n_created,
        )

        # Recrear tabla sin la columna vieja `comision`.
        conn.exec_driver_sql("""
            CREATE TABLE schedule_entries_tmp (
                id VARCHAR NOT NULL PRIMARY KEY,
                schedule_id VARCHAR NOT NULL,
                codigo_materia VARCHAR NOT NULL,
                dia VARCHAR NOT NULL,
                hora_inicio TIME NOT NULL,
                hora_fin TIME NOT NULL,
                comision_id VARCHAR,
                tipo_clase VARCHAR,
                virtual BOOLEAN,
                FOREIGN KEY (schedule_id) REFERENCES schedules (id),
                FOREIGN KEY (codigo_materia) REFERENCES materias (codigo),
                FOREIGN KEY (comision_id) REFERENCES comisiones (id)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO schedule_entries_tmp
                (id, schedule_id, codigo_materia, dia, hora_inicio,
                 hora_fin, comision_id, tipo_clase, virtual)
            SELECT id, schedule_id, codigo_materia, dia, hora_inicio,
                   hora_fin, comision_id, tipo_clase, virtual
            FROM schedule_entries
        """)
        conn.exec_driver_sql("DROP TABLE schedule_entries")
        conn.exec_driver_sql(
            "ALTER TABLE schedule_entries_tmp RENAME TO schedule_entries"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_schedule_entries_schedule_id "
            "ON schedule_entries (schedule_id)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_schedule_entries_codigo_materia "
            "ON schedule_entries (codigo_materia)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_schedule_entries_comision_id "
            "ON schedule_entries (comision_id)"
        )
        conn.commit()
        logger.info(
            "Migration complete: dropped column `comision` from schedule_entries"
        )


def _migrate_horario_entries_drop_carrera_asignada(eng):
    """Elimina la columna `carrera_asignada` de `horarios` y
    `schedule_entries` (que quedó de un intento previo del refactor,
    donde el override vivía a nivel horario en vez de comisión).

    Mueve los valores existentes a `ComisionDB.carrera_asignada` de la
    comisión referenciada. Si un entry tenía valor pero no tiene
    comision_id (huérfano), el valor se pierde y se emite warning.

    Idempotente: si la columna no existe en ninguna tabla, no hace nada.
    """
    with eng.connect() as conn:
        # HORARIOS
        h_rows = conn.exec_driver_sql(
            "PRAGMA table_info(horarios)"
        ).fetchall()
        h_cols = {r[1] for r in h_rows}
        if "carrera_asignada" in h_cols:
            logger.info(
                "Migrating horarios: dropping carrera_asignada column "
                "(now lives in ComisionDB)"
            )
            # Mover valores a ComisionDB antes de dropear.
            hs_con_valor = conn.exec_driver_sql(
                "SELECT comision_id, carrera_asignada FROM horarios "
                "WHERE carrera_asignada IS NOT NULL"
            ).fetchall()
            for com_id, val in hs_con_valor:
                if not com_id:
                    continue
                conn.exec_driver_sql(
                    "UPDATE comisiones SET carrera_asignada = ? "
                    "WHERE id = ? AND carrera_asignada IS NULL",
                    (val, com_id),
                )
            # Recrear tabla sin carrera_asignada.
            conn.exec_driver_sql("""
                CREATE TABLE horarios_tmp (
                    id VARCHAR NOT NULL PRIMARY KEY,
                    comision_id VARCHAR NOT NULL,
                    codigo_materia VARCHAR NOT NULL,
                    dia VARCHAR NOT NULL,
                    hora_inicio TIME NOT NULL,
                    hora_fin TIME NOT NULL,
                    tipo_clase VARCHAR,
                    aula_id VARCHAR,
                    virtual BOOLEAN,
                    FOREIGN KEY (comision_id) REFERENCES comisiones (id),
                    FOREIGN KEY (codigo_materia) REFERENCES materias (codigo),
                    FOREIGN KEY (aula_id) REFERENCES aulas (id)
                )
            """)
            conn.exec_driver_sql("""
                INSERT INTO horarios_tmp
                    (id, comision_id, codigo_materia, dia, hora_inicio,
                     hora_fin, tipo_clase, aula_id, virtual)
                SELECT id, comision_id, codigo_materia, dia, hora_inicio,
                       hora_fin, tipo_clase, aula_id, virtual
                FROM horarios
            """)
            conn.exec_driver_sql("DROP TABLE horarios")
            conn.exec_driver_sql(
                "ALTER TABLE horarios_tmp RENAME TO horarios"
            )
            for idx_sql in (
                "CREATE INDEX IF NOT EXISTS ix_horarios_comision_id ON horarios (comision_id)",
                "CREATE INDEX IF NOT EXISTS ix_horarios_codigo_materia ON horarios (codigo_materia)",
                "CREATE INDEX IF NOT EXISTS ix_horarios_dia ON horarios (dia)",
                "CREATE INDEX IF NOT EXISTS ix_horarios_aula_id ON horarios (aula_id)",
            ):
                conn.exec_driver_sql(idx_sql)
            conn.commit()

        # SCHEDULE_ENTRIES (columna nunca llegó a llenarse en producción,
        # pero por si quedó del intento previo).
        se_rows = conn.exec_driver_sql(
            "PRAGMA table_info(schedule_entries)"
        ).fetchall()
        se_cols = {r[1] for r in se_rows}
        if "carrera_asignada" in se_cols:
            logger.info(
                "Migrating schedule_entries: dropping carrera_asignada "
                "column (now lives in ComisionDB)"
            )
            se_con_valor = conn.exec_driver_sql(
                "SELECT comision_id, carrera_asignada FROM schedule_entries "
                "WHERE carrera_asignada IS NOT NULL"
            ).fetchall()
            for com_id, val in se_con_valor:
                if not com_id:
                    continue
                conn.exec_driver_sql(
                    "UPDATE comisiones SET carrera_asignada = ? "
                    "WHERE id = ? AND carrera_asignada IS NULL",
                    (val, com_id),
                )
            # La tabla ya se recreó en `_migrate_schedule_entries_a_comision_id`
            # SIN esta columna. Si por algún motivo sobrevivió, la
            # dropeamos ahora. En la práctica esta rama no debería
            # ejecutarse porque la otra migración ya reescribió la
            # tabla. Igual dejamos el chequeo por seguridad.
            conn.exec_driver_sql("""
                CREATE TABLE schedule_entries_tmp2 (
                    id VARCHAR NOT NULL PRIMARY KEY,
                    schedule_id VARCHAR NOT NULL,
                    codigo_materia VARCHAR NOT NULL,
                    dia VARCHAR NOT NULL,
                    hora_inicio TIME NOT NULL,
                    hora_fin TIME NOT NULL,
                    comision_id VARCHAR,
                    tipo_clase VARCHAR,
                    virtual BOOLEAN,
                    FOREIGN KEY (schedule_id) REFERENCES schedules (id),
                    FOREIGN KEY (codigo_materia) REFERENCES materias (codigo),
                    FOREIGN KEY (comision_id) REFERENCES comisiones (id)
                )
            """)
            conn.exec_driver_sql("""
                INSERT INTO schedule_entries_tmp2
                    (id, schedule_id, codigo_materia, dia, hora_inicio,
                     hora_fin, comision_id, tipo_clase, virtual)
                SELECT id, schedule_id, codigo_materia, dia, hora_inicio,
                       hora_fin, comision_id, tipo_clase, virtual
                FROM schedule_entries
            """)
            conn.exec_driver_sql("DROP TABLE schedule_entries")
            conn.exec_driver_sql(
                "ALTER TABLE schedule_entries_tmp2 RENAME TO schedule_entries"
            )
            for idx_sql in (
                "CREATE INDEX IF NOT EXISTS ix_schedule_entries_schedule_id ON schedule_entries (schedule_id)",
                "CREATE INDEX IF NOT EXISTS ix_schedule_entries_codigo_materia ON schedule_entries (codigo_materia)",
                "CREATE INDEX IF NOT EXISTS ix_schedule_entries_comision_id ON schedule_entries (comision_id)",
            ):
                conn.exec_driver_sql(idx_sql)
            conn.commit()


def _migrate_planificacion_cursada_drop_activo(eng):
    """Elimina la columna `activo` de la tabla `planificaciones_cursada`.

    La columna quedaba de cuando existía el concepto de "plan activo del
    ciclo" que definía el patrón para generar clases puntuales. Con la
    deprecación de clases puntuales (2026-07), el flag no cumple ningún
    rol funcional.

    Pasos:
    1. Detectar si la columna `activo` existe (si no, no-op).
    2. Recrear la tabla sin la columna, preservando el resto de los
       campos e índices.

    Idempotente.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql(
            "PRAGMA table_info(planificaciones_cursada)"
        ).fetchall()
        if not rows:
            return  # tabla todavía no creada
        cols = {r[1] for r in rows}
        if "activo" not in cols:
            return  # ya migrada

        logger.info(
            "Migrating planificaciones_cursada: dropping `activo` column"
        )

        conn.exec_driver_sql("""
            CREATE TABLE planificaciones_cursada_tmp (
                id VARCHAR NOT NULL PRIMARY KEY,
                nombre VARCHAR NOT NULL,
                descripcion VARCHAR NOT NULL DEFAULT '',
                ciclo_id VARCHAR NOT NULL,
                schedule_id VARCHAR,
                forecast_metodo_default VARCHAR NOT NULL DEFAULT 'media_movil',
                FOREIGN KEY (ciclo_id) REFERENCES ciclos (id),
                FOREIGN KEY (schedule_id) REFERENCES schedules (id)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO planificaciones_cursada_tmp
                (id, nombre, descripcion, ciclo_id, schedule_id,
                 forecast_metodo_default)
            SELECT id, nombre, descripcion, ciclo_id, schedule_id,
                   forecast_metodo_default
            FROM planificaciones_cursada
        """)
        conn.exec_driver_sql("DROP TABLE planificaciones_cursada")
        conn.exec_driver_sql(
            "ALTER TABLE planificaciones_cursada_tmp "
            "RENAME TO planificaciones_cursada"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_planificaciones_cursada_ciclo_id "
            "ON planificaciones_cursada (ciclo_id)"
        )
        conn.commit()
        logger.info(
            "Migration complete: dropped `activo` from planificaciones_cursada."
        )


def _migrate_grupos_materia(eng):
    """Bootstrap de grupos de materias.

    Crea los grupos base y asigna cada materia al grupo que corresponda.
    Idempotente: si un grupo ya existe (por nombre), no lo pisa; si una
    materia ya tiene ``grupo_id`` seteado, no la reasigna.

    Grupos creados (todos ``DURO``):

    - ``Sin clasificar``: fallback con TODAS las sedes activas.
      ``es_sin_clasificar=True``.
    - ``F``: prefijo ``F`` (excluye FB/FI/FC). DURO Siberia.
    - ``FB``: prefijo ``FB``. DURO Pellegrini.
    - ``FI``: prefijo ``FI``. DURO Pellegrini.
    - ``CE``: prefijo ``CE``. DURO Pellegrini.
    - ``Específicas de <Nombre Carrera>`` (uno por carrera existente).
      DURO con las sedes de ``CarreraSedeDB`` para esa carrera. Si la
      carrera no tiene fila en ``CarreraSedeDB``, lista vacía (fallback
      permisivo).

    Asignación de materias (materia_codigo → grupo_id):

    1. Si la materia ya tiene ``grupo_id`` seteado, se preserva.
    2. Match por prefijo: FB → "FB"; FI → "FI"; CE → "CE";
       F (no FB/FI) → "F".
    3. Si no matchea prefijo y la materia aparece en **exactamente una**
       carrera vía ``plan_estudio`` → "Específicas de <esa Carrera>".
    4. Resto → "Sin clasificar".
    """
    with eng.connect() as conn:
        # Precondición: la tabla grupo_materia tiene que existir. La crea
        # SQLModel.metadata.create_all() antes de este helper.
        table_check = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='grupo_materia'"
        ).fetchone()
        if not table_check:
            logger.warning(
                "_migrate_grupos_materia: tabla grupo_materia no existe, skip"
            )
            return

        # ¿Ya se ejecutó? El grupo "Sin clasificar" existe ⇔ el
        # bootstrap ya corrió. Fix 2026-09-24 (reporte del usuario):
        # antes la "idempotencia" era POR NOMBRE de grupo, así que
        # renombrar un grupo desde la UI hacía que la siguiente carga
        # de página lo RE-CREARA vacío. Semántica correcta:
        #
        # - Bootstrap inicial (DB fresca): crear todos los grupos y
        #   asignar todas las materias.
        # - Corridas posteriores: NO crear ningún grupo. Si hay
        #   materias sin grupo (materias nuevas del catálogo), se
        #   asignan contra los grupos QUE EXISTAN; si el grupo
        #   esperado fue renombrado o borrado, caen a "Sin
        #   clasificar" y el usuario las reubica desde la UI.
        existente_sin_clasificar = conn.exec_driver_sql(
            "SELECT id FROM grupo_materia WHERE es_sin_clasificar = 1 LIMIT 1"
        ).fetchone()
        bootstrap_inicial = existente_sin_clasificar is None
        if not bootstrap_inicial:
            _n_sin_grupo = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM materias WHERE grupo_id IS NULL"
            ).fetchone()[0]
            if _n_sin_grupo == 0:
                return

        # Todas las sedes activas (usadas para el grupo "Sin clasificar"
        # y para chequear qué grupos base tienen sede válida).
        sedes = conn.exec_driver_sql(
            "SELECT id, nombre FROM sedes"
        ).fetchall()
        sede_por_nombre = {s[1]: s[0] for s in sedes}
        sede_ids_todas = [s[0] for s in sedes]

        sede_pellegrini = sede_por_nombre.get("Pellegrini")
        sede_siberia = sede_por_nombre.get("Siberia")

        # ---- 1. Grupo "Sin clasificar" ---------------------------------
        # Sedes registradas como set DURO (fallback permisivo con todas
        # las sedes) — la migración inicial no puebla el set BLANDO.
        if existente_sin_clasificar:
            grupo_sin_clasificar_id = existente_sin_clasificar[0]
        else:
            grupo_sin_clasificar_id = str(uuid_mod.uuid4())
            conn.exec_driver_sql(
                "INSERT INTO grupo_materia "
                "(id, nombre, descripcion, es_sin_clasificar, "
                "chequear_pertenencia_asociadas, "
                "chequear_exclusividad_no_asociadas, "
                "chequear_completitud) "
                "VALUES (?, ?, '', ?, 1, 1, 1)",
                (grupo_sin_clasificar_id, "Sin clasificar", 1),
            )
            for orden, sede_id in enumerate(sede_ids_todas):
                conn.exec_driver_sql(
                    "INSERT INTO grupo_materia_sede "
                    "(grupo_id, sede_id, tipo, orden) "
                    "VALUES (?, ?, ?, ?)",
                    (grupo_sin_clasificar_id, sede_id, "DURO", orden),
                )

        # ---- 2. Grupos base por prefijo --------------------------------
        # (nombre, [sede_id]) — lista puede quedar vacía si no existe
        # la sede referenciada. Cada sede se registra como DURO.
        grupos_base_config: list[tuple[str, list[str]]] = []
        if sede_pellegrini:
            grupos_base_config.append(("FB", [sede_pellegrini]))
            grupos_base_config.append(("FI", [sede_pellegrini]))
            grupos_base_config.append(("CE", [sede_pellegrini]))
        else:
            grupos_base_config.append(("FB", []))
            grupos_base_config.append(("FI", []))
            grupos_base_config.append(("CE", []))
            logger.warning(
                "_migrate_grupos_materia: sede 'Pellegrini' no encontrada; "
                "grupos FB/FI/CE quedan con lista de sedes vacía"
            )
        if sede_siberia:
            grupos_base_config.append(("F", [sede_siberia]))
        else:
            grupos_base_config.append(("F", []))
            logger.warning(
                "_migrate_grupos_materia: sede 'Siberia' no encontrada; "
                "grupo F queda con lista de sedes vacía"
            )

        grupo_id_por_nombre: dict[str, str] = {
            "Sin clasificar": grupo_sin_clasificar_id
        }

        for nombre, sede_ids in grupos_base_config:
            existente = conn.exec_driver_sql(
                "SELECT id FROM grupo_materia WHERE nombre = ? LIMIT 1",
                (nombre,),
            ).fetchone()
            if existente:
                grupo_id_por_nombre[nombre] = existente[0]
                continue
            if not bootstrap_inicial:
                # Re-corrida: no resucitar grupos renombrados/borrados.
                continue
            gid = str(uuid_mod.uuid4())
            conn.exec_driver_sql(
                "INSERT INTO grupo_materia "
                "(id, nombre, descripcion, es_sin_clasificar, "
                "chequear_pertenencia_asociadas, "
                "chequear_exclusividad_no_asociadas, "
                "chequear_completitud) "
                "VALUES (?, ?, '', ?, 1, 1, 1)",
                (gid, nombre, 0),
            )
            for orden, sid in enumerate(sede_ids):
                conn.exec_driver_sql(
                    "INSERT INTO grupo_materia_sede "
                    "(grupo_id, sede_id, tipo, orden) "
                    "VALUES (?, ?, ?, ?)",
                    (gid, sid, "DURO", orden),
                )
            grupo_id_por_nombre[nombre] = gid

        # ---- 3. Grupos "Específicas de <Carrera>" ----------------------
        carreras = conn.exec_driver_sql(
            "SELECT codigo, nombre FROM carreras"
        ).fetchall()
        grupo_id_por_carrera: dict[str, str] = {}
        for cod, nom in carreras:
            gname = f"Específicas de {nom}"
            existente = conn.exec_driver_sql(
                "SELECT id FROM grupo_materia WHERE nombre = ? LIMIT 1",
                (gname,),
            ).fetchone()
            if existente:
                grupo_id_por_carrera[cod] = existente[0]
                continue
            if not bootstrap_inicial:
                # Re-corrida: no resucitar grupos renombrados/borrados.
                continue
            gid = str(uuid_mod.uuid4())
            conn.exec_driver_sql(
                "INSERT INTO grupo_materia "
                "(id, nombre, descripcion, es_sin_clasificar, "
                "chequear_pertenencia_asociadas, "
                "chequear_exclusividad_no_asociadas, "
                "chequear_completitud) "
                "VALUES (?, ?, '', ?, 1, 1, 1)",
                (gid, gname, 0),
            )
            # Sedes: las de la carrera si tiene, sino lista vacía.
            sedes_carrera = conn.exec_driver_sql(
                "SELECT sede_id FROM carrera_sede WHERE carrera_codigo = ?",
                (cod,),
            ).fetchall()
            for orden, (sid,) in enumerate(sedes_carrera):
                conn.exec_driver_sql(
                    "INSERT INTO grupo_materia_sede "
                    "(grupo_id, sede_id, tipo, orden) "
                    "VALUES (?, ?, ?, ?)",
                    (gid, sid, "DURO", orden),
                )
            grupo_id_por_carrera[cod] = gid

        # ---- 4. Asignar materias a grupos ------------------------------
        materias_sin_grupo = conn.exec_driver_sql(
            "SELECT codigo FROM materias WHERE grupo_id IS NULL"
        ).fetchall()
        if not materias_sin_grupo:
            conn.commit()
            return

        n_por_grupo: dict[str, int] = {}
        for (codigo,) in materias_sin_grupo:
            grupo_asignado: str
            # (a) Match por prefijo.
            # `.get(..., sin_clasificar)`: en re-corridas el grupo
            # base puede haber sido renombrado — la materia nueva cae
            # a "Sin clasificar" en vez de resucitarlo (2026-09-24).
            cod_upper = (codigo or "").upper()
            if cod_upper.startswith("FB"):
                grupo_asignado = grupo_id_por_nombre.get(
                    "FB", grupo_sin_clasificar_id)
            elif cod_upper.startswith("FI"):
                grupo_asignado = grupo_id_por_nombre.get(
                    "FI", grupo_sin_clasificar_id)
            elif cod_upper.startswith("CE"):
                grupo_asignado = grupo_id_por_nombre.get(
                    "CE", grupo_sin_clasificar_id)
            elif cod_upper.startswith("F"):
                grupo_asignado = grupo_id_por_nombre.get(
                    "F", grupo_sin_clasificar_id)
            else:
                # (b) Carreras donde aparece la materia. Si es
                # exactamente una → grupo de esa carrera. Si no,
                # "Sin clasificar".
                carreras_de_materia = conn.exec_driver_sql(
                    "SELECT DISTINCT carrera_codigo FROM plan_estudio "
                    "WHERE materia_codigo = ?",
                    (codigo,),
                ).fetchall()
                cods_carreras = {r[0] for r in carreras_de_materia}
                if len(cods_carreras) == 1:
                    unica = next(iter(cods_carreras))
                    grupo_asignado = grupo_id_por_carrera.get(
                        unica, grupo_sin_clasificar_id,
                    )
                else:
                    grupo_asignado = grupo_sin_clasificar_id

            conn.exec_driver_sql(
                "UPDATE materias SET grupo_id = ? WHERE codigo = ?",
                (grupo_asignado, codigo),
            )
            n_por_grupo[grupo_asignado] = n_por_grupo.get(grupo_asignado, 0) + 1

        conn.commit()
        logger.info(
            "_migrate_grupos_materia: asignadas %d materias a %d grupos",
            len(materias_sin_grupo), len(n_por_grupo),
        )


def _migrate_grupo_materia_schema_v2(eng):
    """Rediseño del schema de grupos (2026-09-09).

    Cambios:

    1. ``grupo_materia.modo`` desaparece: cada grupo declara AMBAS
       configuraciones (set DURO y lista BLANDA). El modo por-grupo
       se elige en el panel del asignador.
    2. ``grupo_materia_sede.tipo`` — se agregó en ``_run_migrations``.
       Filas existentes quedan como ``DURO`` por default (preservan
       comportamiento previo del grupo que era todo DURO).
    3. Nueva tabla ``grupo_materia_carrera``: los grupos "Específicas
       de <Carrera>" se auto-asocian a esa carrera. Los transversales
       (F/FB/FI/CE) no se auto-asocian.

    Idempotente: si la columna ``modo`` no existe no recrea nada. La
    auto-asociación a la carrera es de una vez (``migraciones_de_datos``).
    """
    with eng.connect() as conn:
        # ¿Existe la tabla `grupo_materia`? En DBs pre-refactor no.
        rows = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='grupo_materia'"
        ).fetchone()
        if not rows:
            return

        # ¿Sigue existiendo la columna `modo`? Si sí, hay que recrear.
        cols_grupo = conn.exec_driver_sql(
            "PRAGMA table_info(grupo_materia)"
        ).fetchall()
        col_names = {r[1] for r in cols_grupo}
        if "modo" in col_names:
            logger.info(
                "Migrating grupo_materia: dropping `modo` column "
                "(now per-run via LPConfig.modos_por_grupo)"
            )
            conn.exec_driver_sql("""
                CREATE TABLE grupo_materia_tmp (
                    id VARCHAR NOT NULL PRIMARY KEY,
                    nombre VARCHAR NOT NULL UNIQUE,
                    es_sin_clasificar BOOLEAN NOT NULL DEFAULT 0
                )
            """)
            conn.exec_driver_sql("""
                INSERT INTO grupo_materia_tmp (id, nombre, es_sin_clasificar)
                SELECT id, nombre, es_sin_clasificar FROM grupo_materia
            """)
            conn.exec_driver_sql("DROP TABLE grupo_materia")
            conn.exec_driver_sql(
                "ALTER TABLE grupo_materia_tmp RENAME TO grupo_materia"
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_grupo_materia_nombre "
                "ON grupo_materia (nombre)"
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS "
                "ix_grupo_materia_es_sin_clasificar "
                "ON grupo_materia (es_sin_clasificar)"
            )
            conn.commit()

        # Auto-asociación de grupos "Específicas de <Nombre>" a la
        # carrera correspondiente en `grupo_materia_carrera`.
        # Precondición: la tabla `grupo_materia_carrera` debe existir
        # (la crea `SQLModel.metadata.create_all()`).
        tabla_carrera = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='grupo_materia_carrera'"
        ).fetchone()
        if not tabla_carrera:
            return

        # Una sola vez: antes se repetía en cada arranque y volvía a asociar
        # el grupo a su carrera aunque el usuario hubiera quitado la
        # asociación.
        nombre_migracion = "grupos_especificas_asociadas_a_carrera"
        if _migracion_aplicada(conn, nombre_migracion):
            return

        grupos = conn.exec_driver_sql(
            "SELECT id, nombre FROM grupo_materia "
            "WHERE nombre LIKE 'Específicas de %'"
        ).fetchall()
        carreras = conn.exec_driver_sql(
            "SELECT codigo, nombre FROM carreras"
        ).fetchall()
        nombre_a_codigo = {nombre: codigo for codigo, nombre in carreras}

        for grupo_id, grupo_nombre in grupos:
            # Nombre del grupo = "Específicas de <Nombre Carrera>".
            car_nombre = grupo_nombre.replace("Específicas de ", "", 1)
            cod = nombre_a_codigo.get(car_nombre)
            if cod is None:
                continue
            # Idempotencia: si ya está asociado, no lo dupliquemos.
            existente = conn.exec_driver_sql(
                "SELECT 1 FROM grupo_materia_carrera "
                "WHERE grupo_id = ? AND carrera_codigo = ? LIMIT 1",
                (grupo_id, cod),
            ).fetchone()
            if existente:
                continue
            conn.exec_driver_sql(
                "INSERT INTO grupo_materia_carrera (grupo_id, carrera_codigo) "
                "VALUES (?, ?)",
                (grupo_id, cod),
            )
        _marcar_migracion(conn, nombre_migracion)
        conn.commit()


# Renumeración correlativa de las restricciones del programa lineal
# (2026-10-01): R2 y R8 eran restricciones reformuladas que dejaron
# huecos en la numeración. R1 no cambia.
EQUIVALENCIAS_CODIGOS_RESTRICCIONES = {
    "R3": "R2", "R4": "R3", "R5": "R4", "R6": "R5", "R7": "R6",
    "R9": "R7", "R10": "R8", "R11": "R9", "R12": "R10", "R13": "R11",
    "R14": "R12",
}
_CODIGO_RESTRICCION = re.compile(r"(?<![A-Za-z0-9])R(\d{1,2})(?![A-Za-z0-9])")


def renumerar_codigos_restricciones(texto: str) -> str:
    """Pasa los códigos viejos de restricción a los nuevos en un texto.

    Las equivalencias se aplican todas a la vez (una R13 vieja queda en
    R11, no en R9) y sólo sobre códigos aislados: "R13-camino" sí,
    "R100" o "AR10" no.
    """
    return _CODIGO_RESTRICCION.sub(
        lambda m: EQUIVALENCIAS_CODIGOS_RESTRICCIONES.get(m.group(0), m.group(0)), texto,
    )


def _migrate_modos_de_fabrica(eng):
    """Agrega ``grupo_materia.modo_asignacion`` y le pone a cada grupo el
    modo de fábrica (``modo_de_fabrica``: los valores del informe).

    La columna se agrega acá y no en la lista de ``ALTER TABLE`` porque
    ``_migrate_grupo_materia_schema_v2`` recrea la tabla en bases viejas y
    la perdería. Los valores se ponen **una sola vez** por base (queda en
    ``migraciones_de_datos``): lo que el usuario cambie después no se pisa
    (D-036). En una base nueva ``create_all`` ya creó la columna y esto sólo
    fija el modo de los grupos de la carga inicial.
    """
    from src.database.models import modo_de_fabrica

    nombre = "modos_grupo_valores_informe"
    with eng.connect() as conn:
        tabla = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='grupo_materia'"
        ).fetchone()
        if not tabla:
            return
        columnas = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(grupo_materia)")}
        if "modo_asignacion" not in columnas:
            conn.exec_driver_sql(
                "ALTER TABLE grupo_materia "
                "ADD COLUMN modo_asignacion VARCHAR NOT NULL DEFAULT 'DURO'"
            )
        if _migracion_aplicada(conn, nombre):
            conn.commit()
            return
        carreras_por_grupo: dict[str, list[str]] = {}
        try:
            for gid, carrera in conn.exec_driver_sql(
                "SELECT grupo_id, carrera_codigo FROM grupo_materia_carrera"
            ).fetchall():
                carreras_por_grupo.setdefault(gid, []).append(carrera)
        except Exception:  # la tabla puede no existir en una base muy vieja
            carreras_por_grupo = {}
        for gid, nombre_grupo, sin_clasificar in conn.exec_driver_sql(
            "SELECT id, nombre, es_sin_clasificar FROM grupo_materia"
        ).fetchall():
            conn.exec_driver_sql(
                "UPDATE grupo_materia SET modo_asignacion = ? WHERE id = ?",
                (
                    modo_de_fabrica(
                        nombre_grupo, bool(sin_clasificar),
                        carreras_por_grupo.get(gid, []),
                    ),
                    gid,
                ),
            )
        _marcar_migracion(conn, nombre)
        conn.commit()


def _migrate_codigos_restricciones(eng):
    """Renumera los códigos de restricción guardados en corridas del
    asignador y en validaciones (``details_json`` y ``error_message``).

    Se aplica una sola vez por base: queda anotada en la tabla
    ``migraciones_de_datos``. Correrla de nuevo no hace nada (si no,
    una R11 ya migrada pasaría a R9).
    """
    nombre = "codigos_restricciones_correlativos"
    columnas = {
        "lp_runs": ("details_json", "error_message"),
        "schedule_validations": ("details_json",),
        "plan_validations": ("details_json",),
    }
    with eng.connect() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS migraciones_de_datos ("
            "nombre VARCHAR PRIMARY KEY, aplicada_en VARCHAR NOT NULL)"
        )
        ya = conn.exec_driver_sql(
            "SELECT 1 FROM migraciones_de_datos WHERE nombre = ?", (nombre,)
        ).fetchone()
        if ya:
            return
        for tabla, cols in columnas.items():
            existentes = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({tabla})")}
            for col in cols:
                if col not in existentes:
                    continue
                filas = conn.exec_driver_sql(
                    f"SELECT rowid, {col} FROM {tabla} WHERE {col} IS NOT NULL"
                ).fetchall()
                for rowid, valor in filas:
                    nuevo = renumerar_codigos_restricciones(valor)
                    if nuevo != valor:
                        conn.exec_driver_sql(
                            f"UPDATE {tabla} SET {col} = ? WHERE rowid = ?", (nuevo, rowid),
                        )
        conn.exec_driver_sql(
            "INSERT INTO migraciones_de_datos (nombre, aplicada_en) VALUES (?, datetime('now'))",
            (nombre,),
        )
        conn.commit()


def _migrate_grupo_materia_sede_pk(eng):
    """Recrea ``grupo_materia_sede`` para que la PK incluya la
    columna ``tipo``.

    En bases creadas antes del rediseño 2026-09-09, la tabla se creó
    con ``PRIMARY KEY (grupo_id, sede_id)``. Cuando el rediseño
    agregó la columna ``tipo`` para permitir que una sede aparezca
    en el mismo grupo con DURO y BLANDO simultáneamente, la
    migración usó ``ALTER TABLE ADD COLUMN``. Pero SQLite no permite
    modificar la PK con ``ALTER``: la constraint UNIQUE quedó sobre
    ``(grupo_id, sede_id)``, así que insertar la misma sede con dos
    tipos distintos rompe con ``IntegrityError``.

    Esta migración detecta el caso y recrea la tabla con la PK
    correcta ``(grupo_id, sede_id, tipo)``, preservando los datos.
    Idempotente: si la PK ya es la correcta, no hace nada.
    """
    with eng.connect() as conn:
        rows = conn.exec_driver_sql(
            "PRAGMA table_info(grupo_materia_sede)"
        ).fetchall()
        if not rows:
            return
        col_names = {r[1] for r in rows}
        if "tipo" not in col_names:
            # Todavía no se agregó `tipo` — otra migración anterior
            # se encarga (`_run_migrations` con el ADD COLUMN).
            return
        # PRAGMA table_info: (cid, name, type, notnull, dflt_value, pk).
        # `pk` > 0 indica que la columna es parte de la PK, y el
        # valor es el orden dentro de la PK.
        pk_cols = sorted(
            (r for r in rows if r[5] > 0), key=lambda r: r[5],
        )
        pk_names = tuple(c[1] for c in pk_cols)
        if pk_names == ("grupo_id", "sede_id", "tipo"):
            return  # ya migrada
        if pk_names not in (("grupo_id", "sede_id"), tuple()):
            logger.warning(
                "grupo_materia_sede tiene PK inesperada %r; "
                "skip migración de PK",
                pk_names,
            )
            return

        logger.info(
            "Recreating grupo_materia_sede con PK "
            "(grupo_id, sede_id, tipo)"
        )
        conn.exec_driver_sql("""
            CREATE TABLE grupo_materia_sede_tmp (
                grupo_id VARCHAR NOT NULL,
                sede_id VARCHAR NOT NULL,
                tipo VARCHAR NOT NULL DEFAULT 'DURO',
                orden INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (grupo_id, sede_id, tipo),
                FOREIGN KEY (grupo_id) REFERENCES grupo_materia (id),
                FOREIGN KEY (sede_id) REFERENCES sedes (id)
            )
        """)
        # `COALESCE(tipo, 'DURO')` porque algunas filas antiguas
        # pueden tener tipo=NULL (el DEFAULT sólo se aplicó a filas
        # nuevas después del ALTER).
        conn.exec_driver_sql("""
            INSERT INTO grupo_materia_sede_tmp
                (grupo_id, sede_id, tipo, orden)
            SELECT grupo_id, sede_id, COALESCE(tipo, 'DURO'), orden
            FROM grupo_materia_sede
        """)
        conn.exec_driver_sql("DROP TABLE grupo_materia_sede")
        conn.exec_driver_sql(
            "ALTER TABLE grupo_materia_sede_tmp "
            "RENAME TO grupo_materia_sede"
        )
        conn.commit()


def _seed_default_sede_if_empty(conn):
    """Sembrar sede 'Pellegrini' si la tabla está vacía. UNA SOLA VEZ.

    Se invoca cuando creamos la DB desde cero (sin filas legacy en aulas).
    Garantiza que la UI de creación de aulas tenga al menos una sede para
    elegir al empezar. Queda registrada aunque ya hubiera sedes: si el
    usuario las borra todas después, no se vuelven a crear en cada arranque.
    """
    nombre = "sede_por_defecto"
    if _migracion_aplicada(conn, nombre):
        return
    n = conn.exec_driver_sql("SELECT COUNT(*) FROM sedes").fetchone()[0]
    if n > 0:
        _marcar_migracion(conn, nombre)
        conn.commit()
        return
    conn.exec_driver_sql(
        # `es_default_comunes` va explícito: cuando la tabla la crea
        # `create_all` (base nueva) la columna es NOT NULL sin default; el
        # `DEFAULT 0` sólo lo tienen las bases migradas con ALTER TABLE.
        "INSERT INTO sedes (id, nombre, es_default_comunes) VALUES (?, ?, 0)",
        (str(uuid_mod.uuid4()), "Pellegrini"),
    )
    _marcar_migracion(conn, nombre)
    conn.commit()


# Bases ya migradas en este proceso (clave: URL del motor). Streamlit
# re-ejecuta cada página en cada interacción y cada página llama
# `init_db()`; el módulo se importa una sola vez por proceso, así que esta
# marca persiste entre reruns y sesiones. Es por URL (no un booleano) para
# que cambiar de base —tests, scripts— vuelva a migrar.
_bases_migradas: set[str] = set()
# Bases cuyo respaldo previo a migrar falló en este proceso. Los reruns de
# Streamlit repiten el aviso sin volver a copiar (65 MB); se reintenta al
# reiniciar la app.
_respaldos_fallidos: dict = {}
_init_lock = threading.Lock()


def reset_init_state() -> None:
    """Olvida qué bases se migraron: el próximo `init_db()` migra de nuevo
    (equivale a un arranque nuevo de la app). Para tests."""
    with _init_lock:
        _bases_migradas.clear()
        _respaldos_fallidos.clear()


def init_db(force: bool = False):
    """Crea las tablas y migra la base, **una sola vez por proceso**.

    Las páginas lo llaman en cada rerun; sólo la primera llamada sobre una
    base hace trabajo. Si la migración falla la base no queda marcada y la
    próxima llamada reintenta. ``force=True`` migra aunque ya se haya hecho.
    Si el respaldo previo falla, no migra: en una página de Streamlit muestra
    el aviso y corta la página; en otro contexto levanta ``RespaldoError``. En
    ambos casos no vuelve a copiar hasta que se reinicie la app.
    Antes de migrar una base existente con una versión nueva de la app hace
    una copia de seguridad (``respaldo.py``).
    """
    # Importar change_log_service registra los hooks SQLAlchemy sobre
    # las entidades trackeadas ANTES de crear las tablas (para que
    # `ChangeLogDB.__table__` este en el metadata al momento de
    # `create_all`). Idempotente: los hooks se registran una sola vez
    # aunque init_db se llame multiples veces.
    from src.services import change_log_service  # noqa: F401
    from src.database import respaldo

    clave = str(engine.url)
    with _init_lock:
        if not force and clave in _bases_migradas:
            return
        # Si la versión de la app cambió desde la última vez, copia la base
        # ANTES de tocarla; si la copia falla, levanta RespaldoError y no
        # migra (la base no queda marcada: la próxima llamada reintenta).
        version = respaldo.version_de_la_app()
        if not force and clave in _respaldos_fallidos:
            fallo = _respaldos_fallidos[clave]
            respaldo.mostrar_en_streamlit_y_cortar(fallo)
            raise fallo
        try:
            respaldo.respaldar_antes_de_migrar(engine, version)
        except respaldo.RespaldoError as e:
            _respaldos_fallidos[clave] = e
            respaldo.mostrar_en_streamlit_y_cortar(e)
            raise
        _respaldos_fallidos.pop(clave, None)
        SQLModel.metadata.create_all(engine)
        _run_migrations(engine)
        respaldo.marcar_version(engine, version)
        _bases_migradas.add(clave)


def get_session() -> Generator[Session, None, None]:
    """
    Get a database session.
    
    Usage:
        with get_session() as session:
            # do stuff with session
    
    Or as a generator for dependency injection:
        for session in get_session():
            # do stuff
    """
    with Session(engine) as session:
        yield session
