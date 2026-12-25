from dataclasses import dataclass

from app.db.models import PhaseStatus


@dataclass(frozen=True)
class PhaseDefinition:
    number: int
    name: str
    in_mvp_stage1: bool
    note: str = ""


AUDIT_PHASE_DEFINITIONS: tuple[PhaseDefinition, ...] = (
    PhaseDefinition(1, "Conexión y reconocimiento", True),
    PhaseDefinition(2, "Análisis de arquitectura", True),
    PhaseDefinition(3, "Preparación del entorno aislado", True),
    PhaseDefinition(4, "Inventario y planificación de pruebas", True),
    PhaseDefinition(5, "Pruebas funcionales", True),
    PhaseDefinition(6, "Pruebas negativas y de resistencia", True),
    PhaseDefinition(7, "Base de datos", True),
    PhaseDefinition(8, "Seguridad (análisis estático y reglas de app)", True),
    PhaseDefinition(
        9,
        "Rendimiento",
        False,
        "Pendiente de habilitar benchmarks de carga, CPU y memoria en entorno dedicado.",
    ),
    PhaseDefinition(10, "Experiencia de usuario", True),
    PhaseDefinition(11, "Informe y cierre", True),
)


def initial_phase_status(phase_def: PhaseDefinition) -> PhaseStatus:
    return PhaseStatus.pending if phase_def.in_mvp_stage1 else PhaseStatus.not_in_scope
