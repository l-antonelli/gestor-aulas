"""Hallazgo H2 (auditoría de comisiones, D-038/D-039): al reimportar un Excel
con "reemplazar", el cupo, el peso, la carrera asignada y la descripción de una
comisión sólo volvían si el **nombre** coincidía. Pero la documentación dice que
la identidad de una comisión es su **código** (``codigo_comision``): un Excel con
sólo códigos (el nombre cae a ``C<código>``) o una comisión renombrada perdían su
configuración en silencio.

Regla que se prueba: con código declarado, los atributos vuelven por código; el
nombre sirve de respaldo (y es la clave cuando el archivo no trae código). Si una
comisión con configuración manual desaparece del archivo, la vista previa avisa.
"""
from __future__ import annotations

import io
import uuid
from datetime import date, time

import pandas as pd
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.database.models import (
    CarreraDB, ComisionDB, MateriaDB, ScheduleDB, ScheduleEntryDB,
)
from src.services.comision_service import create_comision_for_schedule
from src.services.cronograma_import_service import (
    crear_shadow_import, finalizar_shadow_import,
)

MAT = "MAT101"


@pytest.fixture(name="session")
def session_fixture():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(MateriaDB(
            codigo=MAT, nombre="Análisis I", periodo="cuatrimestral",
            active=True, horas_semanales=6, cupo=30,
        ))
        s.add(CarreraDB(codigo="IE", nombre="Electrónica"))
        s.commit()
        yield s


@pytest.fixture
def sched(session):
    s = ScheduleDB(
        id=str(uuid.uuid4()), ciclo_id=None, nombre="test",
        fecha_upload=date(2026, 3, 1),
    )
    session.add(s)
    session.commit()
    return s


def _comision(session, sched, numero, nombre, *, cupo, coef, desc="", carrera=None,
              dia="Lunes", hi=time(8, 0), hf=time(11, 0)):
    c = create_comision_for_schedule(
        session, sched.id, MAT, nombre=nombre, numero=numero,
    )
    c.cupo, c.coef_asignacion, c.descripcion = cupo, coef, desc
    c.carrera_asignada = carrera
    session.add(c)
    session.add(ScheduleEntryDB(
        id=str(uuid.uuid4()), schedule_id=sched.id, codigo_materia=MAT,
        dia=dia, hora_inicio=hi, hora_fin=hf, comision_id=c.id,
    ))
    session.commit()
    return c


def _excel(filas: list[dict]) -> io.BytesIO:
    buf = io.BytesIO()
    pd.DataFrame(filas).to_excel(buf, index=False)
    buf.seek(0)
    buf.name = "carga.xlsx"  # type: ignore[attr-defined]
    return buf


def _fila(codigo=None, nombre=None, dia="Lunes", hi="08:00", hf="11:00"):
    f = {"codigo_materia": MAT, "dia": dia, "hora_inicio": hi, "hora_fin": hf}
    if codigo is not None:
        f["codigo_comision"] = codigo
    if nombre is not None:
        f["nombre_comision"] = nombre
    return f


def _reimportar(session, sched, filas):
    shadow, prev = crear_shadow_import(session, sched.id, _excel(filas))
    finalizar_shadow_import(session, shadow.id)
    session.expire_all()
    coms = session.exec(
        select(ComisionDB).where(ComisionDB.schedule_id == sched.id)
        .order_by(ComisionDB.numero)  # type: ignore[arg-type]
    ).all()
    return {c.numero: c for c in coms}, prev


@pytest.fixture
def dos_con_atributos(session, sched):
    _comision(session, sched, 1, "Mañana", cupo=70, coef=0.7,
              desc="aula grande", carrera="IE")
    _comision(session, sched, 2, "Tarde", cupo=71, coef=0.3,
              desc="lab", carrera=None, dia="Martes")


class TestAtributosPorCodigo:
    def test_excel_con_solo_codigos_conserva_la_configuracion(
        self, session, sched, dos_con_atributos,
    ):
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=1), _fila(codigo=2, dia="Martes"),
        ])
        assert (coms[1].cupo, coms[1].descripcion, coms[1].carrera_asignada) == (70, "aula grande", "IE")
        assert coms[1].coef_asignacion == pytest.approx(0.7)
        assert (coms[2].cupo, coms[2].descripcion) == (71, "lab")
        assert coms[2].coef_asignacion == pytest.approx(0.3)
        # el nombre sí es el que trae el archivo (C<código>)
        assert coms[1].nombre == "C1"

    def test_renombrar_conservando_el_codigo_conserva_la_configuracion(
        self, session, sched, dos_con_atributos,
    ):
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=1, nombre="Turno A"),
            _fila(codigo=2, nombre="Tarde", dia="Martes"),
        ])
        assert coms[1].nombre == "Turno A"
        assert (coms[1].cupo, coms[1].carrera_asignada) == (70, "IE")
        assert coms[1].coef_asignacion == pytest.approx(0.7)

    def test_intercambiar_codigos_manteniendo_nombres_la_configuracion_sigue_al_nombre(
        self, session, sched, dos_con_atributos,
    ):
        # D-041: se empareja primero por NOMBRE y después por código
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=2, nombre="Mañana"),
            _fila(codigo=1, nombre="Tarde", dia="Martes"),
        ])
        assert (coms[2].nombre, coms[2].cupo) == ("Mañana", 70)
        assert (coms[1].nombre, coms[1].cupo) == ("Tarde", 71)

    def test_si_el_codigo_cambia_pero_el_nombre_coincide_se_usa_el_nombre(
        self, session, sched, dos_con_atributos,
    ):
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=5, nombre="Mañana"),
            _fila(codigo=2, nombre="Tarde", dia="Martes"),
        ])
        assert coms[5].cupo == 70 and coms[5].carrera_asignada == "IE"

    def test_un_codigo_nuevo_no_hereda_la_configuracion_de_otra(
        self, session, sched, dos_con_atributos,
    ):
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=1), _fila(codigo=2, dia="Martes"),
            _fila(codigo=3, nombre="Nueva", dia="Jueves"),
        ])
        assert coms[3].cupo == 30           # el de la materia
        assert coms[3].carrera_asignada is None
        assert coms[3].descripcion == ""

    def test_una_configuracion_no_se_usa_dos_veces(
        self, session, sched, dos_con_atributos,
    ):
        # La comisión 3 se llama como la 1 vieja ("Mañana"): por nombre se
        # queda con su configuración; la que declara el código 1 con otro
        # nombre ya no la encuentra (se usó una vez) y arranca por defecto.
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=1, nombre="Otra"),
            _fila(codigo=3, nombre="Mañana", dia="Jueves"),
            _fila(codigo=2, nombre="Tarde", dia="Martes"),
        ])
        assert coms[3].cupo == 70 and coms[3].carrera_asignada == "IE"
        assert coms[1].cupo == 30 and coms[1].carrera_asignada is None

    def test_sin_codigo_sigue_identificando_por_nombre(
        self, session, sched, dos_con_atributos,
    ):
        coms, _ = _reimportar(session, sched, [
            {"codigo_materia": MAT, "comision": "mañana", "dia": "Lunes",
             "hora_inicio": "08:00", "hora_fin": "11:00"},
            {"codigo_materia": MAT, "comision": "Tarde", "dia": "Martes",
             "hora_inicio": "08:00", "hora_fin": "11:00"},
        ])
        por_nombre = {c.nombre.lower(): c for c in coms.values()}
        assert por_nombre["mañana"].cupo == 70
        assert por_nombre["tarde"].cupo == 71


class TestAvisoCuandoSePierdeConfiguracion:
    def test_avisa_si_desaparece_una_comision_con_carrera_o_descripcion(
        self, session, sched, dos_con_atributos,
    ):
        _, prev = _reimportar(session, sched, [_fila(codigo=1)])
        avisos = [w for w in prev.warnings if "Tarde" in w]
        assert len(avisos) == 1
        assert MAT in avisos[0] and "2" in avisos[0]
        assert "carrera" in avisos[0] and "descripción" in avisos[0]

    def test_no_avisa_por_cupo_ni_peso_solamente(self, session, sched):
        # el peso 1.0 del cronograma y un cupo distinto no son "configuración":
        # avisar por eso salta casi siempre (ronda 2, T2-B)
        _comision(session, sched, 1, "A", cupo=30, coef=1.0)
        _comision(session, sched, 2, "B", cupo=99, coef=1.0, dia="Martes")
        _, prev = _reimportar(session, sched, [_fila(codigo=1, nombre="A")])
        assert not [w for w in prev.warnings if "configuración" in w]

    def test_no_avisa_si_todas_se_conservan(
        self, session, sched, dos_con_atributos,
    ):
        _, prev = _reimportar(session, sched, [
            _fila(codigo=1), _fila(codigo=2, dia="Martes"),
        ])
        assert not [w for w in prev.warnings if "configuración" in w]


class TestAvisoCuandoLaConfiguracionPasaAOtroNombre:
    """Ronda 2, T2-A: si una configuración se entrega por código a una comisión
    con OTRO nombre, se dice."""

    def test_avisa_que_la_carrera_de_manana_paso_a_noche_por_el_codigo_1(
        self, session, sched, dos_con_atributos,
    ):
        _, prev = _reimportar(session, sched, [
            _fila(codigo=1, nombre="Noche"),
            _fila(codigo=2, nombre="Tarde", dia="Martes"),
        ])
        avisos = [w for w in prev.warnings if "pasó a" in w]
        assert len(avisos) == 1
        assert "Mañana" in avisos[0] and "Noche" in avisos[0]
        assert "código 1" in avisos[0]

    def test_no_avisa_si_el_nombre_coincide(self, session, sched, dos_con_atributos):
        _, prev = _reimportar(session, sched, [
            _fila(codigo=1, nombre="Mañana"),
            _fila(codigo=2, nombre="Tarde", dia="Martes"),
        ])
        assert not [w for w in prev.warnings if "pasó a" in w]

    def test_no_avisa_si_la_configuracion_era_solo_cupo_y_peso(self, session, sched):
        _comision(session, sched, 1, "A", cupo=99, coef=1.0)
        _, prev = _reimportar(session, sched, [_fila(codigo=1, nombre="Otra")])
        assert not [w for w in prev.warnings if "pasó a" in w]


class TestComisionSinCodigoNoRecuperaUnNumeroDeclaradoPorOtra:
    """Revisión R1, forma nueva (ronda 2): una comisión sin código no recupera
    el número que tenía si el archivo se lo declara a otra: se autoderiva. Y
    ninguna comisión del archivo se descarta por el orden de las filas."""

    @pytest.fixture
    def con_noche(self, session, sched):
        _comision(session, sched, 1, "Mañana", cupo=70, coef=0.5)
        _comision(session, sched, 2, "Noche", cupo=71, coef=0.5, dia="Martes",
                  desc="aula del fondo")

    def _entradas(self, session, sched, nombre):
        c = session.exec(
            select(ComisionDB).where(ComisionDB.schedule_id == sched.id)
            .where(ComisionDB.nombre == nombre)
        ).one()
        return c, len(session.exec(
            select(ScheduleEntryDB).where(ScheduleEntryDB.comision_id == c.id)
        ).all())

    def _filas(self, noche_primero: bool):
        manana = _fila(codigo=1, nombre="Mañana")
        tarde = _fila(codigo=2, nombre="Tarde", dia="Miércoles")
        noche = _fila(nombre="Noche", dia="Martes")            # sin código
        return [noche, manana, tarde] if noche_primero else [manana, tarde, noche]

    @pytest.mark.parametrize("noche_primero", [False, True])
    def test_se_importan_las_tres_y_noche_se_autoderiva(
        self, session, sched, con_noche, noche_primero,
    ):
        coms, prev = _reimportar(session, sched, self._filas(noche_primero))
        nombres = {c.nombre: c for c in coms.values()}
        assert set(nombres) == {"Mañana", "Tarde", "Noche"}
        assert nombres["Tarde"].numero == 2
        assert nombres["Mañana"].numero == 1
        assert nombres["Noche"].numero not in (1, 2)
        assert len({c.numero for c in coms.values()}) == 3
        # ninguna se descarta entera: todas conservan su horario
        for n in ("Mañana", "Tarde", "Noche"):
            assert self._entradas(session, sched, n)[1] == 1
        # y no hubo errores de "código ya usado"
        assert not [w for w in prev.warnings if "ya está usado" in w or "ya existe" in w]

    @pytest.mark.parametrize("noche_primero", [False, True])
    def test_noche_conserva_su_configuracion_por_nombre(
        self, session, sched, con_noche, noche_primero,
    ):
        coms, _ = _reimportar(session, sched, self._filas(noche_primero))
        noche = next(c for c in coms.values() if c.nombre == "Noche")
        assert noche.cupo == 71 and noche.descripcion == "aula del fondo"
        tarde = next(c for c in coms.values() if c.nombre == "Tarde")
        assert tarde.descripcion == ""          # no heredó la de Noche por el código 2

    def test_si_el_archivo_declara_el_codigo_de_todas_no_hay_conflicto(
        self, session, sched, con_noche,
    ):
        coms, _ = _reimportar(session, sched, [
            _fila(codigo=1, nombre="Mañana"),
            _fila(codigo=2, nombre="Tarde", dia="Miércoles"),
            _fila(codigo=3, nombre="Noche", dia="Martes"),
        ])
        assert coms[3].nombre == "Noche" and coms[3].cupo == 71
        assert coms[2].nombre == "Tarde"

    def test_el_chequeo_de_seguridad_rechaza_numeros_repetidos(self, session, sched):
        """Red de seguridad por si algún camino futuro deja dos comisiones con
        el mismo número: se rechaza con un mensaje que dice cuál."""
        from src.services.cronograma_import_service import (
            ImportPreview, MateriaEnPreview, _verificar_numeros_unicos,
        )
        _comision(session, sched, 1, "A", cupo=30, coef=0.5)
        _comision(session, sched, 1, "B", cupo=30, coef=0.5, dia="Martes")
        prev = ImportPreview(schedule_id=sched.id, materias=[MateriaEnPreview(
            materia_codigo=MAT, materia_nombre="x", resolution_type="direct",
        )])
        with pytest.raises(ValueError) as exc:
            _verificar_numeros_unicos(session, sched.id, prev)
        assert "código 1" in str(exc.value) and "'A'" in str(exc.value)


class TestMateriasIgnoradasNoSeVerifican:
    """C6 (revisión final de #10): un número repetido que ya venía de antes en una
    materia que el usuario mandó a "ignorar" no debe rechazar el archivo entero."""

    def _prev(self, sched):
        from src.services.cronograma_import_service import (
            ImportPreview, MateriaEnPreview,
        )
        return ImportPreview(schedule_id=sched.id, materias=[MateriaEnPreview(
            materia_codigo=MAT, materia_nombre="x", resolution_type="direct",
        )])

    def test_si_la_materia_se_ignora_el_duplicado_viejo_no_rechaza(self, session, sched):
        from src.services.cronograma_import_service import _verificar_numeros_unicos
        _comision(session, sched, 1, "A", cupo=30, coef=0.5)
        _comision(session, sched, 1, "B", cupo=30, coef=0.5, dia="Martes")
        _verificar_numeros_unicos(
            session, sched.id, self._prev(sched), materias_ignoradas=[MAT],
        )

    def test_si_no_se_ignora_sigue_rechazando(self, session, sched):
        from src.services.cronograma_import_service import _verificar_numeros_unicos
        _comision(session, sched, 1, "A", cupo=30, coef=0.5)
        _comision(session, sched, 1, "B", cupo=30, coef=0.5, dia="Martes")
        with pytest.raises(ValueError):
            _verificar_numeros_unicos(session, sched.id, self._prev(sched))

    def test_commit_import_con_ignorar_no_rechaza_el_archivo(self, session, sched):
        from src.services.cronograma_import_service import commit_import
        _comision(session, sched, 1, "A", cupo=30, coef=0.5)
        _comision(session, sched, 1, "B", cupo=30, coef=0.5, dia="Martes")
        res = commit_import(session, self._prev(sched), {MAT: "ignorar"})
        assert res.materias_ignoradas == [MAT]
