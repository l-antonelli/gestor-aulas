"""
SQLModel database models.

These models mirror the domain entities but add database persistence.
They use SQLModel which combines Pydantic validation with SQLAlchemy ORM.
"""

from sqlalchemy import CheckConstraint, event
from sqlmodel import SQLModel, Field, Relationship
from typing import Optional
from datetime import date, datetime, time
import uuid


# =============================================================================
# Configuration Models
# =============================================================================

class ConfiguracionHoraria(SQLModel, table=True):
    """Configuración global de parámetros horarios."""
    __tablename__ = "configuracion_horaria"

    id: int = Field(default=1, primary_key=True)
    granularidad_minutos: int = Field(default=15, ge=5, le=60)
    hora_inicio_operativo: time = Field(default=time(7, 0))
    hora_fin_operativo: time = Field(default=time(23, 0))
    dias_operativos: str = Field(default="Lunes,Martes,Miércoles,Jueves,Viernes,Sábado")


# =============================================================================
# Link Tables (for M:M relationships)
# =============================================================================

class PlanCarreraVersionDB(SQLModel, table=True):
    """Version de un plan de estudios para una carrera.

    El flag ``active`` marca la versión "vigente" de la carrera. Como
    máximo una versión por carrera puede estar activa a la vez (el
    servicio garantiza la unicidad). Las configuraciones globales del
    sistema (filtros de ubicación curricular, chequeos de
    consistencia por grupo, etc.) usan la versión activa para
    resolver "qué materias corresponden hoy a cada carrera-año-cuatri".

    Las versiones inactivas se conservan para poder seguir corriendo
    ciclos de años anteriores (cada ciclo referencia sus
    versiones via ``CicloPlanVersionDB``).
    """
    __tablename__ = "plan_carrera_version"

    id: str = Field(primary_key=True)  # UUID
    carrera_codigo: str = Field(foreign_key="carreras.codigo", index=True)
    nombre: str  # e.g., "Plan Original", "Plan 2025"
    descripcion: str = Field(default="")
    fecha_creacion: date
    active: bool = Field(default=False, index=True)


class CicloPlanVersionDB(SQLModel, table=True):
    """Bridge: que versiones de plan aplican a un ciclo."""
    __tablename__ = "ciclo_plan_version"

    ciclo_id: str = Field(foreign_key="ciclos.id", primary_key=True)
    plan_version_id: str = Field(foreign_key="plan_carrera_version.id", primary_key=True)


class PlanEstudioDB(SQLModel, table=True):
    """Relacion M:M entre Materia y Carrera con ubicacion curricular, versionada."""
    __tablename__ = "plan_estudio"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    plan_version_id: str = Field(foreign_key="plan_carrera_version.id", index=True)
    materia_codigo: str = Field(foreign_key="materias.codigo", index=True)
    carrera_codigo: str = Field(foreign_key="carreras.codigo", index=True)
    anio_plan: Optional[int] = Field(default=None, ge=1, le=6)
    cuatrimestre_plan: Optional[str] = Field(default=None)  # "1C", "2C", "Anual", or None
    correlativas: str = Field(default="")
    optativa: bool = Field(default=False)


class CorrelativaDB(SQLModel, table=True):
    """Correlativas: materias que deben aprobarse antes de cursar otra."""
    __tablename__ = "correlativas"

    carrera_codigo: str = Field(foreign_key="carreras.codigo", primary_key=True)
    materia_codigo: str = Field(foreign_key="materias.codigo", primary_key=True)
    materia_correlativa_codigo: str = Field(foreign_key="materias.codigo", primary_key=True)


class DictadoCicloDB(SQLModel, table=True):
    """Bridge table: links Dictado to Ciclo (M:N for anuales spanning 2 ciclos)."""
    __tablename__ = "dictado_ciclo"

    dictado_id: str = Field(foreign_key="dictados.id", primary_key=True)
    ciclo_id: str = Field(foreign_key="ciclos.id", primary_key=True)


# =============================================================================
# Solution Domain Models - Temporal
# =============================================================================

class CicloDB(SQLModel, table=True):
    """
    Período lectivo (cuatrimestre).
    Ejemplo: 2024-1C, 2024-2C
    """
    __tablename__ = "ciclos"

    id: str = Field(primary_key=True)  # Ej: "2024-1C", "2024-2C"
    anio: int = Field(ge=2020, le=2100)
    numero: int = Field(ge=1, le=2)  # 1 = primer cuatri, 2 = segundo cuatri
    fecha_inicio: date
    fecha_fin: date
    descripcion: str = Field(default="")

    # Relationships
    dictados: list["DictadoDB"] = Relationship(
        back_populates="ciclos",
        link_model=DictadoCicloDB
    )
    plan_versions: list["PlanCarreraVersionDB"] = Relationship(
        link_model=CicloPlanVersionDB
    )
    schedules: list["ScheduleDB"] = Relationship(back_populates="ciclo")
    planificaciones: list["PlanificacionCursadaDB"] = Relationship(back_populates="ciclo")


class DictadoDB(SQLModel, table=True):
    """
    Instancia de una materia ofrecida en un periodo.
    dictado_codigo es la display key: "MAT101-2025-2C" (cuatrimestral) o "MAT101-2025" (anual).
    Linked to ciclos via DictadoCicloDB bridge table.
    """
    __tablename__ = "dictados"

    id: str = Field(primary_key=True)  # UUID
    materia_codigo: str = Field(foreign_key="materias.codigo", index=True)
    dictado_codigo: str = Field(default="", index=True)  # Display key, e.g. "MAT101-2025-2C"
    inicio_dictado: Optional[date] = Field(default=None)
    fin_dictado: Optional[date] = Field(default=None)
    # Override de virtualidad a nivel dictado. Sigue "nivel mas
    # especifico manda" (ver `resolve_virtual`):
    #   None  = heredar de la materia (default).
    #   True  = forzar virtual, aunque la materia sea presencial.
    #   False = forzar presencial, aunque la materia sea virtual.
    virtual: Optional[bool] = Field(default=None)

    # Relationships
    materia: Optional["MateriaDB"] = Relationship(back_populates="dictados")
    ciclos: list[CicloDB] = Relationship(
        back_populates="dictados",
        link_model=DictadoCicloDB
    )


# =============================================================================
# Problem Domain Models
# =============================================================================

class CarreraDB(SQLModel, table=True):
    """Carrera universitaria."""
    __tablename__ = "carreras"

    codigo: str = Field(primary_key=True, min_length=1)
    nombre: str = Field(min_length=1)
    titulo_otorgado: str = Field(default="")
    duracion_anios: int = Field(default=5, ge=1)
    cantidad_materias: Optional[int] = Field(default=None, ge=1)
    dicta_recursado: bool = Field(default=True)

    # Relationships
    materias: list["MateriaDB"] = Relationship(
        back_populates="carreras",
        link_model=PlanEstudioDB
    )
    plan_versions: list["PlanCarreraVersionDB"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[PlanCarreraVersionDB.carrera_codigo]"}
    )


class MateriaDB(SQLModel, table=True):
    """Asignatura académica."""
    __tablename__ = "materias"

    codigo: str = Field(primary_key=True, min_length=1)
    nombre: str = Field(min_length=1)
    codigo_guarani: Optional[str] = Field(default=None)
    cupo: Optional[int] = Field(default=None, gt=0)
    horas_semanales: Optional[float] = Field(default=None, gt=0)
    horas_teoria: Optional[float] = Field(default=None, ge=0)
    horas_laboratorio: Optional[float] = Field(default=None, ge=0)
    periodo: str = Field(default="cuatrimestral")  # "anual" o "cuatrimestral"
    active: bool = Field(default=True)
    virtual: bool = Field(default=False)
    optativa: bool = Field(default=False)
    # Override del flag de recursado de la carrera. None = usar el de la
    # carrera (default). True/False fuerza el comportamiento para esta
    # materia, sin importar lo que diga la carrera.
    dicta_recursado: Optional[bool] = Field(default=None)
    # Grupo de materias al que pertenece esta materia (partición estricta:
    # cada materia pertenece a exactamente un grupo). Determina la config
    # de sedes admisibles para el LP (R8/R10). Nullable a nivel schema
    # porque SQLite no permite ADD COLUMN NOT NULL con FK; la validación
    # de "siempre asignada" se hace en service layer, y la migración
    # garantiza que todas las materias existentes queden asignadas.
    grupo_id: Optional[str] = Field(
        default=None, foreign_key="grupo_materia.id", index=True,
    )

    # Relationships
    comisiones: list["ComisionDB"] = Relationship(back_populates="materia")
    carreras: list[CarreraDB] = Relationship(
        back_populates="materias",
        link_model=PlanEstudioDB
    )
    dictados: list[DictadoDB] = Relationship(back_populates="materia")


class ComisionDB(SQLModel, table=True):
    """División de una materia para distribuir alumnos.

    Una comisión pertenece a UN cronograma (``schedule_id``) O bien a UN
    plan de cursada (``plan_cursada_id``), pero no a ambos a la vez. El
    service layer valida el XOR (no hay constraint de DB por SQLite).

    - Comisión de **cronograma** (``schedule_id`` seteado): plantilla que
      define atributos (nombre, cupo, carrera_asignada, ...) para las
      entries de ese cronograma. Al generar un plan desde el cronograma,
      estas comisiones se **clonan** al plan (nuevos IDs) preservando
      atributos, para que el plan tenga ciclo de vida independiente.
    - Comisión de **plan** (``plan_cursada_id`` seteado): entidad viva
      del plan de cursada. Los ``HorarioDB`` del plan apuntan aca.

    El campo ``carrera_asignada`` es sólo una **etiqueta visual** (ej.
    una comisión de una materia común organizada para alumnos de
    Electrónica): no interviene en la asignación de aulas. Las sedes
    admisibles las define el grupo de la materia (``GrupoMateriaDB``).
    """
    __tablename__ = "comisiones"

    id: str = Field(primary_key=True)
    materia_codigo: str = Field(foreign_key="materias.codigo", index=True)
    dictado_id: Optional[str] = Field(default=None, foreign_key="dictados.id", index=True)
    plan_cursada_id: Optional[str] = Field(default=None, foreign_key="planificaciones_cursada.id", index=True)
    # Comisión "template" de un cronograma. XOR con plan_cursada_id: el
    # service layer valida que exactamente uno de los dos esté seteado.
    schedule_id: Optional[str] = Field(default=None, foreign_key="schedules.id", index=True)
    comision_key: str = Field(default="")  # "{dictado_codigo}-{numero:03d}"
    nombre: str = Field(default="Comisión Única")
    # `numero` es display-only, no identifier. El identity de una
    # comisión es su `id` (UUID). Se mantiene para que el usuario pueda
    # numerarlas 1/2/3 a su criterio.
    numero: int = Field(ge=1, default=1)
    cupo: int = Field(gt=0)
    descripcion: str = Field(default="")
    # Coeficiente de distribucion de inscriptos esperados entre comisiones
    # del mismo dictado. La suma de coef de comisiones de un mismo dictado
    # deberia ser ~1.0 (validacion en service layer, no constraint de DB).
    # Default 1.0 para que sea consistente cuando hay una sola comision.
    coef_asignacion: float = Field(default=1.0, ge=0, le=1)
    # Etiqueta visual: carrera para la que se organizó la comisión. No
    # interviene en la asignación de aulas (la sede la define el grupo de
    # la materia). None (default) = sin etiqueta.
    carrera_asignada: Optional[str] = Field(
        default=None, foreign_key="carreras.codigo", index=True,
    )

    # Relationships
    materia: Optional[MateriaDB] = Relationship(back_populates="comisiones")
    plan_cursada: Optional["PlanificacionCursadaDB"] = Relationship(
        back_populates="comisiones",
        sa_relationship_kwargs={"foreign_keys": "[ComisionDB.plan_cursada_id]"}
    )
    horarios: list["HorarioDB"] = Relationship(back_populates="comision")


class SedeDB(SQLModel, table=True):
    """Sede física donde se ubican las aulas.

    Modelada como entidad propia (en vez de un string libre en `AulaDB.sede`)
    para permitir referenciarla desde otras entidades. El nombre es único
    globalmente.

    ``es_default_comunes`` está **deprecado**: reemplazado por
    ``GrupoMateriaDB`` (los grupos definen qué sedes son admisibles para
    cada conjunto de materias). Se conserva la columna como legacy
    durante la transición pero no la leen ni el LP ni la UI.
    """
    __tablename__ = "sedes"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    nombre: str = Field(min_length=1, unique=True, index=True)
    es_default_comunes: bool = Field(default=False, index=True)
    # Horario operativo propio de la sede (2026-10-02). Vacío = sin
    # restricción adicional (rige la configuración horaria general).
    # Si está cargado, un horario que empieza antes de la apertura o
    # termina después del cierre no puede ir a un aula de esta sede.
    hora_apertura: Optional[time] = Field(default=None)
    hora_cierre: Optional[time] = Field(default=None)


class CarreraSedeDB(SQLModel, table=True):
    """Tabla M:N entre carreras y sedes habilitadas para sus materias.

    .. deprecated::
        Reemplazada por ``GrupoMateriaDB`` + ``GrupoMateriaSedeDB``. La
        preferencia de una carrera queda modelada por el grupo de sus
        materias específicas (típicamente "Específicas de <Carrera>"). Se
        conserva la tabla como legacy durante la transición pero no la
        leen ni el LP ni la UI. Retiro trackeado por separado.
    """
    __tablename__ = "carrera_sede"

    carrera_codigo: str = Field(foreign_key="carreras.codigo", primary_key=True)
    sede_id: str = Field(foreign_key="sedes.id", primary_key=True)


# Grupos que el informe (Tabla 9) corre en modo BLANDO: son los criterios
# vigentes de la facultad y los valores de fábrica del modo de cada grupo
# (D-061). Todo otro grupo, incluidos los nuevos, arranca en DURO. Los
# nombres se comparan sin tildes ni mayúsculas.
GRUPOS_BLANDOS_DE_FABRICA = frozenset({
    "f",
    "ingenieria civil",
    "ingenieria electrica",
    "ingenieria electronica",
    "ingenieria mecanica",
    "lic. en fisica",
    "tuia",
})


# Códigos de las carreras cuyo grupo propio corre BLANDO en el informe: A
# (Electrónica), C (Civil), E (Eléctrica), M (Mecánica), LF (Lic. en Física) e
# IA (TUIA).
CARRERAS_BLANDAS_DE_FABRICA = frozenset({"A", "C", "E", "M", "LF", "IA"})


def _normalizar_nombre_grupo(nombre: str) -> str:
    import unicodedata
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", nombre)
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def modo_de_fabrica(
    nombre: str,
    es_sin_clasificar: bool = False,
    carreras_asociadas: "list[str] | tuple[str, ...] | None" = None,
) -> str:
    """Modo de asignación (``"DURO"`` o ``"BLANDO"``) que trae de fábrica un
    grupo. "Sin clasificar" y los nombres de ``GRUPOS_BLANDOS_DE_FABRICA`` son
    BLANDO. Además, un grupo asociado a **una sola** carrera se decide por esa
    carrera (``CARRERAS_BLANDAS_DE_FABRICA``): así se reconocen los grupos de
    una base vieja, que se llaman "Específicas de <Carrera>". Los grupos
    transversales (varias carreras) quedan como dice su nombre."""
    if es_sin_clasificar or _normalizar_nombre_grupo(nombre) == "sin clasificar":
        return "BLANDO"
    if _normalizar_nombre_grupo(nombre) in GRUPOS_BLANDOS_DE_FABRICA:
        return "BLANDO"
    if carreras_asociadas is not None and len(set(carreras_asociadas)) == 1:
        if next(iter(set(carreras_asociadas))) in CARRERAS_BLANDAS_DE_FABRICA:
            return "BLANDO"
    return "DURO"


class GrupoMateriaDB(SQLModel, table=True):
    """Grupo de materias con **dos configuraciones de sede** convivientes.

    Cada grupo define, para su conjunto de materias:

    - **Set DURO** — sedes admisibles cuando el LP corre con modo DURO
      para ese grupo. Las materias del grupo sólo se asignan a aulas
      de este set. Si el set está vacío, fallback permisivo (todas
      admisibles).
    - **Lista BLANDA ordenada** — sedes preferidas cuando el LP corre
      con modo BLANDO. La primera es la preferida (cost 0), el resto
      son alternativas (suman ``λ_sede_pref``). Sin filtro por sede.

    El **modo del grupo** (``modo_asignacion``) es el que usa el
    asignador por defecto; el panel lo precarga y la corrida lo puede
    cambiar para esa corrida sola (``LPConfig.modos_por_grupo``). Trae
    de fábrica los valores del informe (``modo_de_fabrica``).

    Cada ``MateriaDB`` pertenece a exactamente un grupo (partición
    estricta enforzada en service layer). El grupo con
    ``es_sin_clasificar=True`` es el fallback donde caen las materias
    que no fueron asignadas a un grupo específico; sólo puede haber
    uno con este flag en True.

    ``GrupoMateriaCarreraDB`` (M:N grupo↔carrera) asocia carreras al
    grupo. La asociación se usa **sólo para el chequeo de
    consistencia** (verificar que todas las materias exclusivas de
    una carrera estén en algún grupo asociado). No dispara sync
    automático.
    """
    __tablename__ = "grupo_materia"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    nombre: str = Field(min_length=1, unique=True, index=True)
    descripcion: str = Field(default="")
    es_sin_clasificar: bool = Field(default=False, index=True)
    # Modo con el que el asignador trata al grupo: "DURO" filtra por el set
    # duro de sedes; "BLANDO" no filtra y prefiere la lista blanda. No se
    # llama `modo` a propósito: `_migrate_grupo_materia_schema_v2` borra esa
    # columna de bases viejas.
    # server_default: las altas por SQL crudo (carga inicial) no lo mandan.
    modo_asignacion: str = Field(
        default="DURO", sa_column_kwargs={"server_default": "DURO"},
    )
    # Flags que gobiernan qué chequea `chequear_consistencia_grupo`.
    # Los 3 activados = chequeo exclusivo/exhaustivo (comportamiento
    # más estricto, recomendado para grupos transversales). Apagar
    # un flag desactiva selectivamente ese eje del chequeo.
    #
    # 1) `chequear_pertenencia_asociadas` (ajena por no pertenencia):
    #    si ON, marca como ajena cualquier materia del grupo que
    #    NO aparezca en el plan vigente de al menos una carrera
    #    asociada. Sirve para grupos donde toda materia del grupo
    #    debe pertenecer a alguna carrera asociada.
    chequear_pertenencia_asociadas: bool = Field(default=True)
    # 2) `chequear_exclusividad_no_asociadas` (ajena por contaminación):
    #    si ON, marca como ajena cualquier materia del grupo que
    #    aparezca ADEMÁS en el plan vigente de alguna carrera NO
    #    asociada. Sirve para enforzar exclusividad: "esta materia
    #    debe ser propia de las carreras asociadas, no compartida
    #    con otras".
    chequear_exclusividad_no_asociadas: bool = Field(default=True)
    # 3) `chequear_completitud` (faltantes):
    #    si ON, busca materias que corresponden al grupo pero no
    #    están: materias que aparecen en el plan vigente de las
    #    carreras asociadas y respetan las reglas de exclusividad
    #    activas, pero están en otro grupo. Apagar este flag
    #    silencia las faltantes sin desactivar las ajenas.
    chequear_completitud: bool = Field(default=True)


class GrupoMateriaSedeDB(SQLModel, table=True):
    """M:N entre ``GrupoMateriaDB`` y ``SedeDB``, con **tipo y orden**.

    Cada fila declara "esta sede pertenece al set del grupo, con este
    tipo":

    - ``tipo = "DURO"``: la sede es admisible cuando el LP corre en
      modo DURO para el grupo. El ``orden`` se conserva para
      estabilidad visual pero no tiene semántica.
    - ``tipo = "BLANDO"``: la sede pertenece a la lista blanda
      ordenada. El ``orden`` es semántico (0 = preferida). Sedes con
      ``orden`` mayor son alternativas con costo ``λ_sede_pref``.

    Una misma sede puede aparecer con ambos tipos (DURO y BLANDO)
    para el mismo grupo — son configuraciones independientes.
    """
    __tablename__ = "grupo_materia_sede"

    grupo_id: str = Field(foreign_key="grupo_materia.id", primary_key=True)
    sede_id: str = Field(foreign_key="sedes.id", primary_key=True)
    # ``tipo`` es parte de la PK compuesta para permitir que una sede
    # aparezca en ambos sets (DURO y BLANDO) del mismo grupo.
    tipo: str = Field(primary_key=True, default="DURO")  # "DURO" | "BLANDO"
    orden: int = Field(default=0, ge=0)


class GrupoMateriaCarreraDB(SQLModel, table=True):
    """M:N entre ``GrupoMateriaDB`` y ``CarreraDB``.

    Asocia un grupo con las carreras a las que "pertenece" a efectos
    del chequeo de consistencia: para cada carrera asociada, se
    puede verificar si las materias exclusivas de esa carrera en su
    plan activo están todas en el grupo. La asociación no afecta al
    LP ni a la resolución de sedes.
    """
    __tablename__ = "grupo_materia_carrera"

    grupo_id: str = Field(foreign_key="grupo_materia.id", primary_key=True)
    carrera_codigo: str = Field(
        foreign_key="carreras.codigo", primary_key=True,
    )


class AulaDB(SQLModel, table=True):
    """Espacio físico donde se dictan las clases."""
    __tablename__ = "aulas"

    # ID opaco autogenerado. No se ingresa manualmente desde la UI.
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    sede_id: str = Field(foreign_key="sedes.id", index=True)
    # Código display editable. Único globalmente. Si el usuario no lo provee
    # al crear el aula, se autoderiva como "{sede.nombre}-{nombre}" con
    # espacios reemplazados por guiones.
    codigo_aula: str = Field(min_length=1, unique=True, index=True)
    nombre: str = Field(min_length=1)
    capacidad: int = Field(gt=0)
    tipo: str = Field(default="teorica")
    descripcion: str = Field(default="")
    # Un aula desactivada no la usa el asignador ni se ofrece en la
    # reasignación manual, pero se conserva para los planes que ya la
    # tienen asignada (en lugar de borrarla).
    activa: bool = Field(default=True, index=True)

    # Relationships (none currently active)


class HorarioDB(SQLModel, table=True):
    """Horario de dictado: asocia una comisión con un día y rango horario.

    El ``aula_id`` representa el AULA DEL PATRÓN: el LP la asigna y las
    ``ClaseDB`` heredan por default ese aula. Las excepciones puntuales
    por fecha se modelan en ``ClaseDB.aula_id`` con
    ``aula_asignada_manualmente=True``.

    Invariante virtual/tipo (2026-09-24, ver
    ``normalizar_tipo_virtual``): virtual explícito ⇒ teorica;
    laboratorio ⇒ presencial explícito (virtual=0, no NULL — así la
    herencia del dictado nunca vuelve virtual a un laboratorio). Los
    CHECK sólo rigen en tablas creadas a partir de esta fecha (SQLite
    no permite agregarlos a tablas existentes); para bases viejas la
    garantía sigue siendo el service layer + el chequeo estructural
    ``lab_virtual``.
    """
    __tablename__ = "horarios"
    __table_args__ = (
        CheckConstraint(
            "NOT (virtual = 1 AND "
            "(tipo_clase IS NULL OR tipo_clase <> 'teorica'))",
            name="ck_horarios_virtual_teorica",
        ),
        CheckConstraint(
            "NOT (tipo_clase = 'laboratorio' AND "
            "(virtual IS NULL OR virtual <> 0))",
            name="ck_horarios_lab_presencial",
        ),
    )

    id: str = Field(primary_key=True)
    comision_id: str = Field(foreign_key="comisiones.id", index=True)
    codigo_materia: str = Field(foreign_key="materias.codigo", index=True)
    dia: str = Field(index=True)
    hora_inicio: time
    hora_fin: time
    tipo_clase: Optional[str] = Field(default=None)  # "teorica", "laboratorio" o None (sin determinar)
    # Aula del patron: la que el LP asigna al horario semanal. Las
    # ClaseDB heredan este valor al generarse (`generate_clases_for_plan`)
    # y al editarse el patron via `cambiar_aula_horario`. Si None, el
    # patron no tiene aula asignada (LP no corrio o se edito el slot).
    aula_id: Optional[str] = Field(
        default=None, foreign_key="aulas.id", index=True,
    )
    # True si la aula del patrón fue seteada por una edición manual del
    # usuario. El asignador respeta estas asignaciones por default
    # (toggle "Respetar ediciones manuales" del panel de aulas). Si
    # False, el aula la asignó (o va a asignar) el asignador.
    # El usuario puede marcar/desmarcar este flag desde el diálogo de
    # reasignación y desde la tabla de manuales.
    aula_asignada_manualmente: bool = Field(default=False)
    # Override de virtualidad a nivel horario. Sigue la regla "nivel
    # mas especifico manda" (ver `resolve_virtual`):
    #   None  = heredar del dictado (default).
    #   True  = forzar virtual, aunque el dictado sea presencial.
    #   False = forzar presencial, aunque el dictado sea virtual.
    # Permite mezclar modalidades dentro de un mismo dictado (ej. una
    # comision con 2 horarios: 1 virtual + 1 presencial).
    virtual: Optional[bool] = Field(default=None)

    # Relationships
    comision: Optional[ComisionDB] = Relationship(back_populates="horarios")



# NOTE: AsignacionAulaDB has been removed. Aula assignments are now done
# via ClaseDB.aula_id field.


# =============================================================================
# Schedule & Planning Models
# =============================================================================

class ScheduleDB(SQLModel, table=True):
    """A schedule upload: represents a set of horario entries from a file."""
    __tablename__ = "schedules"

    id: str = Field(primary_key=True)  # UUID
    ciclo_id: Optional[str] = Field(default=None, foreign_key="ciclos.id", index=True)
    nombre: str
    fecha_upload: date
    source_filename: str = Field(default="")

    # Shadow schedule para el preview del importer masivo (Fase G del
    # rediseño 2026-09-15). Si `es_shadow_import=True`, este schedule
    # es una copia temporal creada por el importer que combina las
    # entries del destino con las nuevas del archivo, para que el
    # usuario pueda visualizarlas, editarlas y validarlas antes de
    # confirmar. Al confirmar se aplican las diferencias al destino
    # y se borra el shadow. Al cancelar se borra directamente.
    # `shadow_target_schedule_id` apunta al schedule destino real.
    es_shadow_import: bool = Field(default=False, index=True)
    shadow_target_schedule_id: Optional[str] = Field(
        default=None, foreign_key="schedules.id", index=True,
    )

    # Relationships
    ciclo: Optional[CicloDB] = Relationship(back_populates="schedules")
    entries: list["ScheduleEntryDB"] = Relationship(back_populates="schedule")


class ScheduleEntryDB(SQLModel, table=True):
    """A single row from a schedule file: materia + dia + hora + comision opcional.

    ``comision_id`` es la FK a ``ComisionDB`` (una comisión "template"
    del cronograma). Puede ser None si el entry todavía no fue asignado
    a una comisión concreta.

    Invariante virtual/tipo (2026-09-24): misma que en ``HorarioDB``
    (virtual explícito ⇒ teorica; laboratorio ⇒ presencial
    explícito). Ver ``normalizar_tipo_virtual``.
    """
    __tablename__ = "schedule_entries"
    __table_args__ = (
        CheckConstraint(
            "NOT (virtual = 1 AND "
            "(tipo_clase IS NULL OR tipo_clase <> 'teorica'))",
            name="ck_schedule_entries_virtual_teorica",
        ),
        CheckConstraint(
            "NOT (tipo_clase = 'laboratorio' AND "
            "(virtual IS NULL OR virtual <> 0))",
            name="ck_schedule_entries_lab_presencial",
        ),
    )

    id: str = Field(primary_key=True)  # UUID
    schedule_id: str = Field(foreign_key="schedules.id", index=True)
    codigo_materia: str = Field(foreign_key="materias.codigo", index=True)
    dia: str
    hora_inicio: time
    hora_fin: time
    # FK a ComisionDB con schedule_id igual a este entry.schedule_id.
    # Reemplaza al viejo campo `comision: Optional[int]` (identificador
    # de facto por indice, no entidad real). None = entry sin comisión
    # asignada.
    comision_id: Optional[str] = Field(
        default=None, foreign_key="comisiones.id", index=True,
    )
    tipo_clase: Optional[str] = Field(default=None)  # "teorica", "laboratorio" o None (sin determinar)
    # Override de virtualidad a nivel entry del cronograma. Se propaga
    # a HorarioDB.virtual al generar el plan. Sigue la misma semantica
    # de 3 estados que HorarioDB:
    #   None  = heredar (del dictado / materia, resuelto en el LP).
    #   True  = forzar virtual, aunque el dictado sea presencial.
    #   False = forzar presencial, aunque el dictado sea virtual.
    # Permite mezclar modalidades dentro de un dictado (ej. una teorica
    # virtual + un laboratorio presencial).
    virtual: Optional[bool] = Field(default=None)

    # Relationships
    schedule: Optional[ScheduleDB] = Relationship(back_populates="entries")


class ScheduleValidationDB(SQLModel, table=True):
    """Snapshot historico de una validacion de cronograma contra un ciclo.

    Cada vez que el usuario corre 'Prevalidar cronograma contra ciclo' se
    inserta una fila. La UI por defecto muestra la mas reciente para el par
    (schedule_id, ciclo_id), pero se mantienen todas para auditoria.

    El snapshot de detalle (faltantes_por_carrera, extras, particion_details,
    etc.) se guarda como JSON serializado en `details_json` para reconstruir
    la vista sin recomputar.
    """
    __tablename__ = "schedule_validations"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    schedule_id: str = Field(foreign_key="schedules.id", index=True)
    ciclo_id: str = Field(foreign_key="ciclos.id", index=True)
    validated_at: datetime = Field(default_factory=datetime.utcnow)

    # Snapshot del cronograma al momento de validar (para detectar staleness)
    entry_count_at_validation: int = Field(ge=0)
    # Snapshot del set de dictados activos del ciclo (para detectar staleness
    # cuando cambian los dictados sin que cambie el cronograma).
    dictado_count_at_validation: int = Field(default=0, ge=0)

    # Resumen general
    n_materias: int = Field(ge=0)
    n_clases: int = Field(ge=0)
    total_horas: float = Field(ge=0)

    # Cobertura vs ciclo
    n_esperadas: int = Field(ge=0)
    n_cubiertas: int = Field(ge=0)
    n_faltantes: int = Field(ge=0)
    n_extra: int = Field(default=0, ge=0)

    # Resumen de laboratorios
    n_con_lab_asignado: int = Field(default=0, ge=0)
    n_lab_fijo: int = Field(default=0, ge=0)
    n_lab_reserva: int = Field(default=0, ge=0)
    n_lab_pendiente: int = Field(default=0, ge=0)

    # Particion teoria/lab
    particion_valid: bool = Field(default=True)
    particion_n_infactibles: int = Field(default=0, ge=0)
    # Conflictos de horario detectados con comisiones auto-derivadas del
    # cronograma (mismas reglas que `preview_plan_from_schedule`). Si > 0,
    # generar el plan probablemente arroje los mismos conflictos en el tab
    # Detalle. El detalle estructurado va en `details_json["conflictos"]`.
    n_conflictos_horarios: int = Field(default=0, ge=0)

    # Bloqueos de camino de cursada detectados sobre el cronograma
    # (R11-camino-cronograma, Fase B del rediseño 2026-09-15). Cuenta
    # grupos (carrera, año, cuatri) donde ninguna combinación de
    # comisiones derivadas del preview evita solapamientos + advertencias
    # por cap de combinaciones. Detalle en `details_json["camino_bloqueos"]`.
    n_camino_bloqueos: int = Field(default=0, ge=0)

    # Horarios que no respetan `ConfiguracionHoraria` (Fase H.1 del
    # rediseño 2026-09-15): día no operativo, fuera del rango
    # operativo o no múltiplo de la granularidad. Detalle en
    # `details_json["horarios_fuera_config"]`.
    n_horarios_fuera_config: int = Field(default=0, ge=0)

    # Config aplicada a la validacion (toggle "excluir optativas").
    # Si cambia entre runs, la validacion queda stale.
    # Las virtuales SI cuentan para cobertura/conflictos (no necesitan aula
    # pero estructuralmente deben ser consistentes); solo las optativas
    # se excluyen completamente del computo cuando esta activo.
    # `excluir_virtuales_optativas` queda como columna legacy (snapshots
    # historicos); el campo activo es `excluir_optativas`.
    excluir_virtuales_optativas: bool = Field(default=False)
    excluir_optativas: bool = Field(default=False)

    # Hash de contenido del cronograma + inputs relevantes del ciclo al
    # momento de validar (Fase A del rediseño 2026-09-15). Sirve para
    # detectar cambios que no mueven `entry_count_at_validation` ni
    # `dictado_count_at_validation` — por ejemplo, mover una clase de
    # lunes a martes o editar `PlanEstudioDB.optativa`. Vacío en
    # snapshots historicos: en ese caso `is_validation_stale` cae al
    # comportamiento previo (comparacion de counts).
    content_hash: str = Field(default="")

    # Snapshot de detalle (JSON-serialized para reconstruccion de la UI)
    details_json: str = Field(default="{}")


class PlanValidationDB(SQLModel, table=True):
    """Snapshot historico de una validacion de un plan de cursada.

    Espejo de ScheduleValidationDB pero sobre PlanificacionCursadaDB. Las
    "materias del set" salen de ComisionDB del plan; los conflictos usan
    `validar_conflictos_horarios_plan` con los pares ignorados de
    IgnoredConflictDB filtrados.

    Cada vez que el usuario corre "Validar plan" se inserta una fila. La UI
    por defecto muestra la mas reciente; se mantienen todas para auditoria.
    """
    __tablename__ = "plan_validations"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    plan_cursada_id: str = Field(
        foreign_key="planificaciones_cursada.id", index=True,
    )
    validated_at: datetime = Field(default_factory=datetime.utcnow)

    # Snapshots para staleness
    comision_count_at_validation: int = Field(ge=0)
    horario_count_at_validation: int = Field(ge=0)
    dictado_count_at_validation: int = Field(default=0, ge=0)

    # Config aplicada (toggle "excluir optativas"). Las virtuales cuentan;
    # solo optativas se descartan cuando esta activo. El campo viejo
    # `excluir_virtuales_optativas` queda como legacy.
    excluir_virtuales_optativas: bool = Field(default=False)
    excluir_optativas: bool = Field(default=False)

    # Resumen general (espejo de ScheduleValidationDB, sin lab breakdown
    # porque los labs viven a nivel cronograma)
    n_materias: int = Field(ge=0)
    n_clases: int = Field(ge=0)
    total_horas: float = Field(ge=0)
    n_esperadas: int = Field(ge=0)
    n_cubiertas: int = Field(ge=0)
    n_faltantes: int = Field(ge=0)
    n_extra: int = Field(default=0, ge=0)

    # Particion teoria/lab
    particion_valid: bool = Field(default=True)
    particion_n_infactibles: int = Field(default=0, ge=0)

    # Conflictos
    n_conflictos_horarios: int = Field(default=0, ge=0)
    n_conflictos_ignorados: int = Field(default=0, ge=0)

    # Hash de contenido del plan + inputs relevantes al momento de
    # validar (Fase A del rediseño 2026-09-15, simetrico con
    # ScheduleValidationDB). Vacío en snapshots historicos.
    content_hash: str = Field(default="")

    # Snapshot detalle JSON
    details_json: str = Field(default="{}")


class IgnoredConflictDB(SQLModel, table=True):
    """Par de materias cuyo conflicto de horarios el usuario decidio ignorar.

    Granularidad por par (no por slot horario): si una vez se ignoro,
    queda ignorado aunque cambien los horarios. Se almacena con
    materia_a < materia_b lexicograficamente para deduplicacion.
    """
    __tablename__ = "ignored_conflicts"

    plan_cursada_id: str = Field(
        foreign_key="planificaciones_cursada.id", primary_key=True,
    )
    materia_a: str = Field(primary_key=True)  # ordenado lexicograficamente
    materia_b: str = Field(primary_key=True)  # > materia_a
    razon: str = Field(default="")
    fecha_creacion: datetime = Field(default_factory=datetime.utcnow)


class ScheduleIgnoredConflictDB(SQLModel, table=True):
    """Par de materias cuyo conflicto de horarios se ignora en un
    cronograma (2026-09-30).

    Espejo de ``IgnoredConflictDB`` a nivel cronograma, con la misma
    semántica (granularidad por par, ``materia_a < materia_b``). Al
    generar un plan de cursada desde el cronograma, los pares se copian
    a ``IgnoredConflictDB`` del plan nuevo; desde ahí cada uno los
    gestiona por su cuenta.
    """
    __tablename__ = "schedule_ignored_conflicts"

    schedule_id: str = Field(foreign_key="schedules.id", primary_key=True)
    materia_a: str = Field(primary_key=True)  # ordenado lexicograficamente
    materia_b: str = Field(primary_key=True)  # > materia_a
    razon: str = Field(default="")
    fecha_creacion: datetime = Field(default_factory=datetime.utcnow)


class PlanificacionCursadaDB(SQLModel, table=True):
    """A coursework plan: generated from a schedule, contains comisiones and horarios."""
    __tablename__ = "planificaciones_cursada"

    id: str = Field(primary_key=True)  # UUID
    nombre: str
    descripcion: str = Field(default="")
    ciclo_id: str = Field(foreign_key="ciclos.id", index=True)
    schedule_id: Optional[str] = Field(default=None, foreign_key="schedules.id")
    # Metodo de forecast por defecto que se aplica a todas las materias del
    # plan, salvo override en `MateriaForecastConfigDB`. Valores:
    # "media_movil" | "drift" | "ses".
    forecast_metodo_default: str = Field(default="media_movil")

    # Relationships
    ciclo: Optional[CicloDB] = Relationship(back_populates="planificaciones")
    comisiones: list["ComisionDB"] = Relationship(
        back_populates="plan_cursada",
        sa_relationship_kwargs={"foreign_keys": "[ComisionDB.plan_cursada_id]"}
    )
    clases: list["ClaseDB"] = Relationship(back_populates="plan_cursada")


class ClaseDB(SQLModel, table=True):
    """Instancia puntual de una clase con fecha, expandida desde un ``HorarioDB``.

    .. deprecated::
        **DEPRECADO** (2026-08). El modelo de dominio activo trabaja
        exclusivamente sobre el patrón semanal (``HorarioDB``). ``ClaseDB``
        quedó como cache técnico unidireccional (``HorarioDB`` → ``ClaseDB``)
        que ninguna vista de la UI renderiza. Se conserva sólo para no
        romper cascadas de borrado ni la validación
        ``validar_conflictos_aula_plan``. NO agregar features nuevas
        que dependan de ``ClaseDB``; el retiro completo (drop table +
        limpieza de servicios) está trackeado como tarea pendiente.
        Ver ``project/2. Desarrollo/sesiones/DEPRECACION_CLASEDB.md``.
    """
    __tablename__ = "clases"

    id: str = Field(primary_key=True)  # UUID
    horario_id: str = Field(foreign_key="horarios.id", index=True)
    comision_id: str = Field(foreign_key="comisiones.id", index=True)
    plan_cursada_id: str = Field(foreign_key="planificaciones_cursada.id", index=True)
    dictado_id: Optional[str] = Field(default=None, foreign_key="dictados.id")
    fecha: date
    hora_inicio: time
    hora_fin: time
    executed: bool = Field(default=False)
    aula_id: Optional[str] = Field(default=None, foreign_key="aulas.id")
    tipo_clase: Optional[str] = Field(default=None)  # "teorica", "laboratorio" o None (sin determinar)
    # DEPRECADO: el flag equivalente vive en ``HorarioDB.aula_asignada_manualmente``.
    # Acá siempre se persiste ``False``; ninguna parte del flujo activo lo lee.
    aula_asignada_manualmente: bool = Field(default=False)

    # Relationships
    plan_cursada: Optional[PlanificacionCursadaDB] = Relationship(back_populates="clases")


class MateriaLaboratorioDB(SQLModel, table=True):
    """Tabla link M:N entre materias y laboratorios compatibles para dictar clases de lab."""
    __tablename__ = "materia_laboratorio"

    materia_codigo: str = Field(foreign_key="materias.codigo", primary_key=True)
    aula_id: str = Field(foreign_key="aulas.id", primary_key=True)


class InscripcionHistoricaDB(SQLModel, table=True):
    """Registro historico de inscriptos por materia, año y cuatrimestre.

    Fase E2 del rediseño 2026-09-15: se agregan campos de auditoria
    minima (``updated_at``, ``origen``) para trazabilidad basica.
    No es versionado historico completo — para eso hay que introducir
    una tabla ``InscripcionCambioDB`` en el futuro. Por ahora alcanza
    con saber cuando se toco el registro por ultima vez y quien
    (canal) lo hizo.
    """
    __tablename__ = "inscripciones_historicas"

    materia_codigo: str = Field(foreign_key="materias.codigo", primary_key=True)
    anio: int = Field(primary_key=True)
    cuatrimestre: str = Field(primary_key=True)  # "1C", "2C", "Anual"
    inscriptos: int = Field(ge=0)

    # Auditoria minima (Fase E2). Cada vez que se INSERT/UPDATE la fila,
    # los services que la modifican actualizan ambos campos.
    #   - ``updated_at``: timestamp UTC de la ultima modificacion.
    #   - ``origen``: canal por el que se cargo/actualizo el dato:
    #     * "manual"    → data editor de la pagina Inscriptos.
    #     * "importado" → preview + commit del importer masivo (Fase E1).
    #     * "override"  → resolucion manual desde 'Sin matchear' o
    #                     ediciones bulk que difieren del canal normal.
    # Columnas nullable a nivel schema para no romper snapshots historicos;
    # los services nuevos las llenan siempre.
    updated_at: Optional[datetime] = Field(default=None)
    origen: Optional[str] = Field(default=None, index=True)


class CodigoAliasDB(SQLModel, table=True):
    """Alias persistente de un codigo externo a una materia del catalogo.

    Fase E2 del rediseño 2026-09-15. Cuando el loader/import encuentra
    un codigo que no matchea directamente (ni por ``codigo`` ni por
    ``codigo_guarani``), el usuario puede asociarlo manualmente a una
    materia destino desde la seccion "Sin matchear" de la UI. Esa
    asociacion se persiste aca para que en la siguiente importacion
    el mismo codigo externo se resuelva automaticamente y no vuelva a
    aparecer en "Sin matchear".

    Casos de uso:
    - Codigos historicos de sistemas legacy (Guarani viejo, planillas
      Excel ad-hoc) que difieren del catalogo actual.
    - Typos frecuentes en las planillas de las catedras.
    - Materias con codigo distinto entre carreras que apuntan a la
      misma entidad de dominio.

    PK compuesta ``(codigo_externo)``: cada codigo externo apunta a
    exactamente una materia. Si el usuario reasigna, se actualiza la
    fila existente (upsert).
    """
    __tablename__ = "codigo_alias"

    codigo_externo: str = Field(primary_key=True, index=True)
    materia_codigo: str = Field(foreign_key="materias.codigo", index=True)
    # Auditoria minima igual que InscripcionHistoricaDB.
    updated_at: Optional[datetime] = Field(default_factory=datetime.utcnow)
    origen: str = Field(default="manual")  # "manual" | "importado"
    # Nota libre del usuario ("codigo del sistema X", "typo comun de
    # la catedra Y"). Opcional.
    nota: str = Field(default="")


class MateriaForecastConfigDB(SQLModel, table=True):
    """Override de configuracion de forecast por (plan, materia, cuatri).

    Dos overrides posibles, ambos opcionales:

    - `metodo`: que metodo usar para calcular el forecast (override del
      default del plan). Default por plan vive en
      `PlanificacionCursadaDB.forecast_metodo_default`. La resolucion final
      es: override si existe, sino default de plan.
    - `valor_override`: si esta seteado, FUERZA un valor manual de inscriptos
      esperados, sobreescribiendo cualquier resultado del forecast historico.
      Util cuando el usuario tiene info externa (preinscripcion, datos no
      historicos) o no hay serie historica disponible.

    Cuando `valor_override` es None, `get_forecast_for_materia` calcula
    desde la serie historica usando el metodo resuelto. El valor calculado
    NO se persiste — se recomputa on-demand.
    """
    __tablename__ = "materia_forecast_config"

    plan_cursada_id: str = Field(
        foreign_key="planificaciones_cursada.id", primary_key=True,
    )
    materia_codigo: str = Field(foreign_key="materias.codigo", primary_key=True)
    cuatrimestre: str = Field(primary_key=True)  # "1C" | "2C" | "Anual"
    metodo: Optional[str] = Field(default=None)  # "media_movil"|"drift"|"ses"|None
    valor_override: Optional[float] = Field(default=None, ge=0)


# =============================================================================
# LP de Asignacion de Aulas
# =============================================================================

class LPRunDB(SQLModel, table=True):
    """Snapshot de una corrida del LP de asignacion de aulas.

    Cada vez que el usuario corre el LP se inserta una fila. La UI por
    default muestra la mas reciente (`get_latest_run`). Las anteriores se
    conservan para auditoria y comparacion entre corridas.

    El detalle por horario (gap, aula asignada, t[h] resuelto) se guarda
    serializado en `details_json` para reconstruccion sin recomputar.
    """
    __tablename__ = "lp_runs"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    plan_cursada_id: str = Field(
        foreign_key="planificaciones_cursada.id", index=True,
    )
    run_at: datetime = Field(default_factory=datetime.utcnow)

    # Rango temporal aplicado a ClaseDB.
    fecha_desde: date

    # Configuracion aplicada al LP.
    lambda_over: float = Field(default=10.0, ge=0)
    lambda_under: float = Field(default=1.0, ge=0)
    tol_over: float = Field(default=0.0, ge=0)
    tol_under: float = Field(default=0.20, ge=0)
    # Columna heredada, no se usa: antes guardaba la opción "redistribuir
    # pesos" del asignador, que se quitó. Siempre False. Se conserva porque en
    # las bases existentes es NOT NULL sin valor por defecto (D-040).
    activar_alpha: bool = Field(default=False)  # heredada, no se usa (D-040)
    respetar_ediciones_manuales: bool = Field(default=True)
    timeout_seconds: int = Field(default=300, ge=1)

    # Resultado.
    status: str = Field(default="error")  # "optimal" | "infeasible" | "timeout" | "error"
    objective_value: Optional[float] = Field(default=None)
    n_horarios_total: int = Field(default=0, ge=0)
    n_horarios_asignados: int = Field(default=0, ge=0)
    # Horarios cuyo ``aula_id`` cambió respecto al valor previo en esta
    # corrida. Reemplaza a ``n_clases_actualizadas`` como métrica
    # user-facing "cuántas asignaciones cambiaron".
    n_horarios_reasignados: int = Field(default=0, ge=0)
    # ``n_clases_actualizadas`` cuenta filas ``ClaseDB`` (cache
    # técnico deprecado); se conserva por compatibilidad histórica.
    n_clases_actualizadas: int = Field(default=0, ge=0)
    n_clases_sobreocupadas: int = Field(default=0, ge=0)
    n_clases_subutilizadas: int = Field(default=0, ge=0)
    n_ediciones_manuales_respetadas: int = Field(default=0, ge=0)
    solver_seconds: Optional[float] = Field(default=None, ge=0)
    error_message: str = Field(default="")

    # Snapshot detalle JSON. Estructura:
    # {
    #   "horarios": [
    #     {"horario_id": str, "aula_id": str|None, "tipo_clase": str|None,
    #      "insc": float, "cap": int, "delta": float,
    #      "over": float, "under": float, "estado": "ok"|"sobre"|"sub"},
    #     ...
    #   ]
    # }
    details_json: str = Field(default="{}")


# =============================================================================
# Change Log (Fase 3): auditoria de mutaciones importantes
# =============================================================================

class ChangeLogDB(SQLModel, table=True):
    """Registro de una mutacion importante en el catalogo o configuracion.

    Se genera automaticamente via hooks SQLAlchemy para las entidades
    en `TRACKED_ENTITIES` (ver `change_log_service`). Ademas, los
    servicios pueden emitir eventos de dominio explicitos con `razon`
    (ej. "aceptado desde cronograma X", "promovido a regla desde el
    panel de divergencias").

    Se puede consultar via:
    - Pestaña "Historial" en la pagina de la entidad (filtro por
      entity_type + entity_id).
    - Feed global en el dashboard (ultimos N dias, todas las entidades).
    """
    __tablename__ = "change_log"

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    # Tipo de entidad afectada, ej "MateriaDB", "CarreraDB", "DictadoDB".
    entity_type: str = Field(index=True)
    # PK de la entidad. Puede ser cualquier string (uuid, codigo, etc).
    entity_id: str = Field(index=True)
    # Etiqueta humana para no perder contexto si la entidad se borra.
    # Ej: "MAT101 - Calculo I" para materia, "IA - Ingenieria en
    # Informatica" para carrera.
    entity_label: str = Field(default="")
    # Tipo de mutacion.
    action: str  # "created" | "updated" | "deleted"
    # Campo modificado (para action="updated"). None para create/delete.
    field: Optional[str] = Field(default=None)
    # Valores serializados como JSON (para preservar tipos).
    old_value: Optional[str] = Field(default=None)
    new_value: Optional[str] = Field(default=None)
    # Razon libre proporcionada por el servicio que emitio el evento.
    # Vacio para cambios automaticos capturados por hooks.
    reason: str = Field(default="")
    # Cuando ocurrio.
    when: datetime = Field(
        default_factory=datetime.utcnow, index=True,
    )
    # Origen del cambio para trazabilidad ("ui:ciclos", "ui:validacion",
    # "script:nombre", "auto" para hooks sin contexto explicito).
    origin: str = Field(default="auto", index=True)


# =============================================================================
# Invariante virtual/tipo de clase (2026-09-24)
# =============================================================================
#
# Derivación automática en la frontera del ORM, espejo de
# `normalizar_tipo_virtual` (service layer) y de los CHECK de tabla:
#
# - virtual=True con tipo sin determinar → tipo='teorica' (una clase
#   virtual es siempre teórica).
# - tipo='laboratorio' con virtual=None → virtual=False EXPLÍCITO (el
#   presencial explícito pisa la herencia del dictado/catálogo: un
#   laboratorio nunca puede terminar virtual por herencia).
# - laboratorio + virtual=True NO se corrige acá: es una contradicción
#   real y la rechaza el CHECK de la tabla (IntegrityError).
#
# El service layer sigue siendo la validación primaria (con mensajes
# de error amigables); esto cubre los caminos de escritura que crean
# las filas directo por ORM.

def _derivar_invariante_virtual_tipo(mapper, connection, target) -> None:
    if target.virtual is True and target.tipo_clase is None:
        target.tipo_clase = "teorica"
    elif target.tipo_clase == "laboratorio" and target.virtual is None:
        target.virtual = False


for _modelo_horario in (ScheduleEntryDB, HorarioDB):
    event.listen(
        _modelo_horario, "before_insert",
        _derivar_invariante_virtual_tipo, propagate=True,
    )
    event.listen(
        _modelo_horario, "before_update",
        _derivar_invariante_virtual_tipo, propagate=True,
    )
