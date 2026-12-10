# Gestor de Aulas

Sistema de asignación de aulas para la Facultad de Ciencias Exactas,
Ingeniería y Agrimensura (FCEIA) de la Universidad Nacional de
Rosario. Asiste al proceso de decidir qué aula del catálogo va a
recibir cada horario semanal del cuatrimestre, respetando
capacidad, tipo de aula, sedes admisibles, continuidad intersede y
la partición teoría/laboratorio declarada por cada materia.

El corazón del sistema es un **programa lineal entero** resuelto con
CBC (vía PuLP) que decide simultáneamente el aula de cada horario y,
cuando el cronograma no lo predetermina, el tipo de la clase. La
aplicación es una interfaz web en Streamlit con toda la operatoria
para gestionar el ciclo lectivo completo: carreras, materias,
grupos de materias, planes de estudio versionados, cronogramas,
comisiones, pronóstico de inscriptos y registro de cambios.

---

## Instalar y correr — modo simple (doble click)

**Recomendado para usuarios que sólo quieren usar la aplicación.**
No hace falta instalar Python, ni saber usar la terminal, ni correr
`pip install`. Hay dos caminos: el **instalador de Windows** (el más
fácil) o el **ZIP portable** (Windows y macOS).

### Instalador de Windows (recomendado)

1. Entrar a la [**página de releases del proyecto**](https://github.com/l-antonelli/gestor-aulas/releases/latest).
2. Descargar **`Instalar-GestorAulas-vX.Y.Z.exe`** y hacerle doble click.
3. Windows puede mostrar **"Windows protegió su PC"** (SmartScreen)
   porque el instalador no está firmado digitalmente. Es esperable:
   click en **Más información** → **Ejecutar de todas formas**.
4. Seguir el asistente. No pide permisos de administrador: instala en
   `%LOCALAPPDATA%\Programs\GestorAulas` y deja un acceso directo
   **Gestor de Aulas** en el menú Inicio (y en el Escritorio, si se deja
   tildada la opción).
5. Abrir la aplicación con ese acceso directo. La **primera corrida
   tarda ~1 minuto** y necesita Internet (baja las librerías, igual que
   el ZIP). Se abre sola en el navegador en <http://localhost:8501>.
6. Al abrir la aplicación aparece en la barra de tareas una ventana negra
   **minimizada**, titulada **"Gestor de Aulas: no cerrar"**: esa ventana
   *es* la aplicación. No hay que cerrarla mientras se usa; **cerrarla
   cierra la aplicación** (el navegador deja de responder). Si algo falla
   al arrancar, Windows muestra un cartel que manda a esa ventana (queda
   titulada "Gestor de Aulas: error") con el detalle.
7. Para **cerrar** la aplicación: cerrar esa ventana (abrirla desde la
   barra de tareas y cerrarla).

**Dónde quedan los datos.** La base de datos del usuario vive en
`%LOCALAPPDATA%\GestorAulas\data\database.db`, **fuera** de la carpeta
de la aplicación. La primera vez se crea a partir de la base inicial que
trae el instalador.

La aplicación trabaja siempre sobre **esa copia**: al arrancar aplica
sus migraciones de base de datos (`init_db()`) sobre la copia del
usuario, y la base inicial de la carpeta de la aplicación no se
modifica. Por eso es normal que la base cambie sola la primera vez que
se abre una versión nueva.

- **Actualizar:** correr el instalador de la versión nueva. Reemplaza la
  aplicación y **no pisa** la base de datos.
- **Desinstalar:** desde *Configuración → Aplicaciones*. Pregunta si
  también se quiere borrar la base (y con ella los respaldos); por
  defecto conserva todo.
- **Dos copias, dos bases:** la aplicación instalada y la del ZIP
  portable (que guarda la base en su propia carpeta `data/`) no
  comparten datos. Para pasar los datos de una a otra alcanza con
  copiar el archivo `database.db`.

**Respaldo automático antes de migrar.** Cuando la versión de la
aplicación cambia, antes de migrar la base se guarda una copia en
`%LOCALAPPDATA%\GestorAulas\data\backups`, con nombre
`database_pre-v<versión>_<fecha>.db`. Se conservan las últimas 3; las
más viejas se borran solas. Si el respaldo falla, la aplicación no
migra la base (queda como estaba).

Para **volver a una copia**: cerrar la aplicación (la ventana negra),
copiar el respaldo elegido sobre database.db, renombrándola a
`database.db` (`%LOCALAPPDATA%\GestorAulas\data\database.db`), y abrir
la versión que corresponde: la copia `pre-vX.Y.Z` es la base tal como
estaba antes de migrar a esa versión, así que se abre con la versión
anterior (una versión nueva vuelve a migrarla al arrancar).

Los respaldos viven junto a la base: al desinstalar, si se elige borrar
la base, también se borran los respaldos.

**Datos al instalar.** Si ya existe una base en
`%LOCALAPPDATA%\GestorAulas\data\database.db` (una actualización o una
reinstalación), el asistente pregunta qué hacer con ella: **Conservar mis
datos** (opción por defecto) o **Empezar con la base nueva**; esta última
guarda antes la base actual en `data\backups\` como
`database_antes-de-reinstalar_<fecha>_<hora>.db` (esa copia no se borra sola)
y recién después la reemplaza. Si no hay base previa no pregunta, y una
instalación silenciosa (`/SILENT`, `/VERYSILENT`) conserva los datos, salvo que se pase `/BASENUEVA=1` (la base actual se guarda igual como copia antes de reemplazarla; sin ese parámetro explícito nunca se reemplaza).

**Python propio de la app.** El instalador trae su propio Python
(`%LOCALAPPDATA%\Programs\GestorAulas\python`, de python-build-standalone)
y el lanzador lo usa por ruta: no descarga ni instala ningún Python. Así la app
no depende del que tenga el usuario ni de la *junction* (carpeta enlazada) que
uv crea al instalar Python, que en algunas PC Windows rechaza con
`os error 448` (*untrusted mount point*). Si al abrirla falla la preparación
del entorno, el lanzador recrea el `.venv` una vez, solo; los datos no se
tocan. Si aun así falla, el cartel final dice qué probar y pide copiar el
mensaje.

**Problema conocido.** Al desinstalar, en algunas PC queda la carpeta
vacía `%LOCALAPPDATA%\Programs\GestorAulas` (sin archivos adentro):
Windows la mantiene tomada y el desinstalador no puede borrarla. No
afecta a nada: se puede borrar a mano más tarde (o reiniciando la PC) y
reinstalar sobre ella funciona normalmente.

### ZIP portable (Windows y macOS)

Si no se quiere instalar nada, o se usa macOS: alcanza con descomprimir
un ZIP y hacer doble click.

### Requisitos previos

- **Windows 10/11** (64 bits) o **macOS** (Intel o Apple Silicon).
- **Conexión a Internet la primera vez** que se corre la app (para
  bajar Python y las librerías, ~200 MB). Después funciona offline.
- Aproximadamente **500 MB libres** de disco.

### Paso a paso

1. Entrar a la [**página de releases del proyecto**](https://github.com/l-antonelli/gestor-aulas/releases/latest).
2. Descargar el archivo **`gestor-aulas-vX.Y.Z-portable.zip`** (el que
   dice "portable" en el nombre — trae los binarios listos para
   arrancar sin instalar nada).
3. **Descomprimir el ZIP** en una carpeta cómoda (Escritorio,
   Documentos, etc.). NO abrir la app desde adentro del ZIP.
4. Entrar en la carpeta descomprimida `gestor-aulas`.
5. Doble click al lanzador correspondiente al sistema operativo:
   - **Windows**: doble click a `start.bat`.
   - **macOS**: click derecho sobre `start.command` → **Abrir**
     (la primera vez macOS muestra un aviso de seguridad — es
     esperable porque el lanzador no está firmado; hacer click en
     **Abrir** en el diálogo).
6. Se abre una ventana de terminal. La **primera corrida tarda
   aproximadamente 1 minuto** porque baja Python y las librerías.
   Las siguientes arrancan en pocos segundos.
7. Cuando termina, la aplicación se abre sola en el navegador en
   <http://localhost:8501>. Si no se abre, pegar esa URL a mano.
8. Para **cerrar** la aplicación: cerrar la ventana de terminal.

Todas las instrucciones detalladas y la solución de los problemas típicos
están en el archivo `LEEME.txt` dentro del ZIP.

---

## Instalar y correr — modo desarrollador

**Para colaborar en el código, correr los tests o trabajar sobre el
repositorio directamente.**

### Requisitos previos

- **Python 3.11 o 3.12** (no 3.13 todavía — algunas dependencias no
  están compatibles). Verificable con `python --version`.
- **git** para clonar el repositorio.
- Alrededor de **300 MB libres** para el entorno virtual.

### Clonar el repositorio

```bash
git clone https://github.com/l-antonelli/gestor-aulas.git
cd gestor-aulas
```

Para actualizar a una versión etiquetada:

```bash
git fetch --tags
git checkout v0.13.0   # o la versión más reciente
```

### Instalar dependencias

**Opción A — con `uv`** (recomendado, es la misma herramienta que usa
el modo simple):

```bash
# Instalar uv una sola vez (si aún no está)
curl -LsSf https://astral.sh/uv/install.sh | sh    # macOS / Linux
# powershell -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows

# Crear el entorno y bajar las dependencias
uv sync
```

`uv sync` lee `pyproject.toml` + `uv.lock`, baja Python 3.11 si no
está y arma un `.venv` con las versiones exactas de `uv.lock`.

**Opción B — con `venv` + `pip`** (para quien no quiere instalar
`uv`):

```bash
python3.11 -m venv .venv
source .venv/bin/activate            # macOS / Linux
# .venv\Scripts\activate.bat         # Windows
pip install -r requirements.txt
```

### Correr la aplicación

```bash
# Con uv
uv run streamlit run app/main.py

# O con el venv activado
streamlit run app/main.py
```

Streamlit abre automáticamente el navegador en
<http://localhost:8501>. Para detener: **Ctrl + C** en la terminal.

### Correr los tests

```bash
uv run pytest tests/     # con uv
# o
pytest tests/            # con el venv activado
```

Los tests no requieren infraestructura externa: usan una base SQLite
temporal en memoria. La suite completa pasa sin fallos.

### Reinicializar la base de datos

El repositorio incluye una base pre-cargada en `data/database.db`
con el catálogo actual (carreras, materias, planes de estudio,
aulas). No hace falta cargar nada la primera vez.

Además trae una **base de ejemplo** en `data/ejemplos/database_con_corrida.db`:
la misma base con una asignación de aulas ya corrida (para ver resultados sin
esperar al solver). Para usarla, cerrar la app y copiarla sobre `database.db`.

Para reinicializarla desde los Excel de entrada en `data/input/`:

```bash
uv run python -m scripts.load_initial_data --reset
```

Después del reset hay que recrear desde la UI: nombres y atributos
de carreras, ciclos, dictados, cronogramas y planes de cursada. Ver
[`project/2. Desarrollo/CARGA_DATOS_INICIALES.md`](project/2.%20Desarrollo/CARGA_DATOS_INICIALES.md).

---

## Cómo se distribuye el sistema

El ZIP "portable" que se descarga desde las releases se arma con el
script `scripts/build_portable_zip.sh`. Ese script:

1. Baja los binarios portables de [`uv`](https://docs.astral.sh/uv/)
   para macOS (arm64 y x86_64) y Windows (x86_64) desde el
   [repositorio oficial de Astral](https://github.com/astral-sh/uv/releases).
2. Copia el código del proyecto excluyendo material de desarrollo
   (tests, docs internas, caches, etc.).
3. Empaqueta todo en un único ZIP.

Cuando el usuario final hace doble click al lanzador, `uv` baja
Python 3.11 y las dependencias del proyecto en el cache del sistema
operativo (`~/.cache/uv` en macOS y Linux, `%LOCALAPPDATA%\uv` en
Windows) y las instala en un entorno virtual local. En corridas
siguientes ese cache se reutiliza y todo arranca casi al instante.

### El instalador de Windows

El instalador envuelve **el mismo contenido** que el ZIP portable y no
lo reemplaza: el ZIP se sigue armando igual.

```bash
scripts/build_installer.sh [version]   # deja dist/Instalar-GestorAulas-vX.Y.Z.exe
```

El script corre `scripts/build_portable_zip.sh` (que deja el contenido en
`dist/gestor-aulas/`) y compila `installer/gestor-aulas.iss` con
[Inno Setup](https://jrsoftware.org/isinfo.php): con `iscc` si está en el
`PATH`, y si no con Docker (imagen `amake/innosetup`, Inno Setup sobre
Wine), que es el camino normal desde macOS o Linux. Si no se pasa
versión, la lee de `pyproject.toml`.

| Pieza | Qué hace |
|---|---|
| `installer/gestor-aulas.iss` | Instalación por usuario, acceso directo y desinstalador. El `AppId` **no se cambia nunca**: es lo que hace que una versión nueva actualice a la anterior. |
| `installer/lanzador.bat` | Lo que abre el acceso directo. Fija `DATABASE_URL` hacia `%LOCALAPPDATA%\GestorAulas\data\database.db` y copia ahí la base inicial sólo si no existe. Usa el Python que trae la app (`python\python.exe`, por ruta y sin descargas) y, si `uv sync` falla, recrea el `.venv` una vez. `start.bat` no se usa en la versión instalada. |
| `.github/workflows/release-instalador.yml` | Al publicar una release arma el `.exe` en un Windows de GitHub, lo instala de verdad en un Windows limpio (`prueba-instalacion-windows.yml`) y **sólo si esa prueba pasa** sube a la release ese mismo `.exe`; a mano desde *Actions* deja el `.exe` como artefacto sin tocar ninguna release. |

Notas para quien mantenga esto:

- `build_installer.sh` baja el Python que trae la app (python-build-standalone,
  Windows x64) fijado por URL y SHA256, y lo deja en `dist/gestor-aulas/python`
  después de armar el ZIP (el ZIP portable no lo lleva). Para cambiar de parche:
  nueva URL y hash (están en `SHA256SUMS` de la release) en `PBS_URL` y
  `PBS_SHA256`, respetando el `requires-python` de `pyproject.toml`.
- `.github/workflows/prueba-instalacion-windows.yml` prueba el instalador en
  un Windows limpio (a mano desde *Actions* y en los PRs que tocan `installer/`):
  arma el `.exe`, instala en silencio, abre la app hasta que responde, verifica
  la migración y la copia automática, reinstala y exige que los datos sigan,
  prueba `/BASENUEVA=1` y desinstala. `scripts/prueba_instalacion_windows.ps1`
  se niega a correr fuera de GitHub Actions o sobre una máquina con datos.
- El tag de la release tiene que coincidir con la versión de
  `pyproject.toml` (`vX.Y.Z`); el workflow lo verifica y falla si no.
- El código **no se firma**: SmartScreen avisa en la primera instalación
  (ver arriba). Firmarlo requeriría un certificado de pago.
- Lo que sólo se puede probar en un Windows real: el doble click, el
  acceso directo, la primera corrida (`uv sync`) y el aviso de SmartScreen.

Los detalles completos de por qué elegimos este esquema, qué
alternativas descartamos y cómo se re-empaqueta el sistema para
distribuir una nueva versión están en
[`project/2. Desarrollo/DISTRIBUCION.md`](project/2.%20Desarrollo/DISTRIBUCION.md).

---

## Estructura del repositorio

```
gestor-aulas/
├── app/                        Aplicación Streamlit
│   ├── main.py                 Punto de entrada
│   └── pages/                  Páginas de la UI
├── src/                        Código de la aplicación
│   ├── database/               Modelos ORM y conexión
│   ├── services/               Lógica de dominio
│   ├── ui/                     Componentes reutilizables de la interfaz
│   └── domain/                 Entidades inmutables con validadores
├── data/                       Datos
│   ├── database.db             Base SQLite (incluida en el repo)
│   ├── ejemplos/               Base de ejemplo con una corrida de aulas
│   └── input/                  Excel de entrada
├── installer/                  Instalador de Windows (Inno Setup + lanzador)
├── scripts/                    Carga inicial, ZIP portable, instalador, informe y Drive
├── tests/                      Tests automatizados
├── project/                    Documentación del proyecto
│   └── README.md               Índice maestro de la documentación
├── start.command               Lanzador macOS (sólo en el ZIP portable)
├── start.bat                   Lanzador Windows (sólo en el ZIP portable)
├── LEEME.txt                   Instrucciones para el usuario final
├── pyproject.toml              Configuración del proyecto y dependencias
├── uv.lock                     Versiones exactas de las dependencias
└── requirements.txt            Dependencias en formato pip (opcional)
```

---

## Documentación

Toda la documentación técnica y académica del proyecto vive en la
carpeta [`project/`](project/). El punto de entrada es
[`project/README.md`](project/README.md), que actúa como índice
maestro y remite a:

- **Comprensión del dominio** (`project/0. Planteo/`): anteproyecto
  y modelado conceptual inicial.
- **Diseño de la solución** (`project/1. Diseño/`): modelo de datos,
  arquitectura, planteo formal del programa lineal.
- **Detalles técnicos** (`project/2. Desarrollo/`): implementación y
  guía operativa del asignador, validaciones, ciclos y dictados,
  distribución.
- **Informe académico**: se redacta y se entrega en Google Docs y no
  forma parte del repositorio. Sus anexos están en Drive:
  [Anexo A (documentación técnica)](https://docs.google.com/document/d/1qr_M1OzshpZhwC8t4X6t39mmUxy361aooYKe8k9TVaU/edit),
  [Anexo C (manual de usuario)](https://drive.google.com/drive/folders/1s2bFm00xdUkL2tEWVLMo17t14ThsZzBc) y
  [Anexo D (cronogramas del caso ensayado)](https://drive.google.com/drive/folders/1chE2Si3TqEiAoKsVnKezCm6R1PrwGptv).

Referencias rápidas para arrancar:

- **¿Cómo se opera un ciclo lectivo desde cero?** →
  [`project/2. Desarrollo/CICLOS_Y_DICTADOS.md`](project/2.%20Desarrollo/CICLOS_Y_DICTADOS.md).
- **¿Cómo se usa el asignador de aulas?** →
  [`project/2. Desarrollo/asignador_guia_operativa.md`](project/2.%20Desarrollo/asignador_guia_operativa.md).
- **¿Cómo se distribuye la aplicación?** →
  [`project/2. Desarrollo/DISTRIBUCION.md`](project/2.%20Desarrollo/DISTRIBUCION.md).
- **Manual de usuario completo** → [carpeta de Drive](https://drive.google.com/drive/folders/1s2bFm00xdUkL2tEWVLMo17t14ThsZzBc).

---

## Problemas comunes

**"Windows me dice que el archivo es peligroso"**

Es un falso positivo típico de scripts de arranque sin firmar. En
la ventana "Windows protegió tu equipo", hacer click en **"Más
información"** y después en **"Ejecutar de todas formas"**. La app
sólo corre en tu computadora y no se conecta a internet (más allá
de la descarga inicial de dependencias).

**"macOS me dice 'no se puede abrir porque el desarrollador no puede
verificarse'"**

Es Gatekeeper. Hacer **click derecho** sobre `start.command` (no
doble click) y elegir **"Abrir"** en el menú contextual. Aparece un
diálogo con un botón "Abrir" que hay que tocar. Esto sólo hace
falta la primera vez.

**"streamlit: command not found" (modo desarrollador)**

El entorno virtual no está activado. Correr:

```bash
source .venv/bin/activate
```

y verificar que el prompt de la terminal muestre `(.venv)`.
Alternativamente usar `uv run streamlit ...` que no requiere
activar nada.

**"Puerto 8501 ocupado"**

Cerrar cualquier otra corrida del sistema que haya quedado abierta.
Si aún así falla, correr en otro puerto (modo desarrollador):

```bash
streamlit run app/main.py --server.port 8502
```

**"La primera corrida tarda mucho"**

Es esperable: `uv` está bajando Python 3.11 (~30 MB) y las
librerías del proyecto (~200 MB) al cache del sistema. Corridas
siguientes son casi instantáneas.

**"La app arranca pero no veo la base pre-cargada"**

Verificar que `data/database.db` esté presente en la carpeta
`gestor-aulas` descomprimida. Si al descomprimir el ZIP el archivo
quedó en otra ubicación, moverlo a `data/`.

---

## Licencia y créditos

Proyecto académico desarrollado en el marco del trabajo final de la
carrera de Ingeniería Industrial de FCEIA-UNR. El informe académico
(autores, contexto institucional y bibliografía) se entrega aparte,
en Google Docs.
