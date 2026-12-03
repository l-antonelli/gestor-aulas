# TODO

## Tests rotos pre-existentes

Ninguno: `uv run pytest tests/` pasa completo.

## Deuda

- [ ] `src/services/carrera_sede_service.py` (sedes por carrera y sede default de comunes) quedó sin consumidores en `src/` desde que `build_inputs` resuelve las sedes por grupo de materias (058008e). Sólo lo usan su propio test (`tests/test_carrera_sede_service.py`) y un import sin uso en `tests/test_factibilidad_service.py`. Decidir si se retira junto con su tabla.
