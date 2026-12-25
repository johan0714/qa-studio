"""Traduce hallazgos técnicos de QA a explicaciones claras para personas no técnicas."""

from app.db.models import FindingKind, FindingSeverity

_URGENCY_TEXT: dict[FindingSeverity, str] = {
    FindingSeverity.critical: "Prioridad inmediata: debe corregirse antes de usar el sistema en operación real.",
    FindingSeverity.high: "Prioridad alta: puede afectar operaciones importantes o la seguridad del negocio.",
    FindingSeverity.medium: "Prioridad media: conviene corregirlo pronto para evitar confusiones o fallas futuras.",
    FindingSeverity.low: "Prioridad baja: es una mejora recomendada de calidad y comodidad de uso.",
}


def explain_finding_plainly(
    *,
    title: str,
    description: str,
    module: str,
    functionality_name: str,
    finding_kind: FindingKind,
    severity: FindingSeverity,
    actual_result: str = "",
) -> str:
    """Genera una explicación en lenguaje sencillo y sin jerga técnica para cualquier lector."""
    t = title.lower()
    d = description.lower()
    urgency = _URGENCY_TEXT.get(severity, "")

    if "sin exportación real" in t or "plantilla de ejemplo" in t:
        core = (
            f"En el módulo '{module}', cuando una persona intenta descargar su información en Excel, "
            "el sistema solo entrega un archivo de ejemplo vacío o con pocos datos de muestra en lugar "
            "de descargar todos los registros reales guardados en el negocio."
        )
    elif "etiqueta confusa" in t:
        core = (
            "Un botón tiene un nombre engañoso (por ejemplo 'Descargar Excel') que hace creer al usuario "
            "que va a descargar sus datos reales, cuando en realidad descarga solo una plantilla de ejemplo "
            "para subir información."
        )
    elif "onclick vacío" in t or "sin onclick" in t:
        core = (
            f"En la pantalla de '{module}' hay uno o más botones visibles que podrían no hacer nada al "
            "presionarlos. Para un usuario normal, parece que el sistema se trabó o está dañado."
        )
    elif "tabla sin scroll horizontal" in t:
        core = (
            f"En la pantalla de '{module}' hay una tabla que no está adaptada para pantallas pequeñas. "
            "Al abrirla desde un celular o tableta, algunas columnas pueden quedar cortadas o fuera de la vista."
        )
    elif "alert()" in t:
        core = (
            f"En '{module}' el sistema muestra avisos usando ventanas emergentes antiguas del navegador, "
            "que interrumpen la pantalla y resultan incómodas especialmente en celulares."
        )
    elif "campo numérico sin límite mínimo" in t:
        core = (
            f"El sistema permite escribir números negativos (por ejemplo cantidades, precios o pagos menores a cero) "
            f"en '{functionality_name}'. Si alguien se equivoca al digitar, podría dañar los cálculos o el inventario."
        )
    elif "excepción silenciada" in t:
        core = (
            f"En una parte del módulo '{module}', si ocurre un error inesperado el sistema lo oculta en silencio "
            "en lugar de avisar. Esto puede hacer que un proceso falle sin que nadie se entere."
        )
    elif "consulta sql interpolada" in t or "f-string" in t:
        core = (
            "El programa arma una consulta a la base de datos pegando texto directamente. "
            "Esto es un riesgo grave de seguridad porque un dato malicioso podría alterar o robar información de la base de datos."
        )
    elif "sin rollback" in t:
        core = (
            f"Si ocurre una falla a mitad de una operación de guardado en '{module}', el sistema no revierte "
            "automáticamente los cambios incompletos, lo que puede dejar datos descuadrados."
        )
    elif "fallback quemado" in t or "hardcoded" in d:
        core = (
            "La clave secreta que protege las sesiones de los usuarios tiene un valor fijo escrito en el código. "
            "Si el sistema se publica sin cambiar esa clave, alguien externo podría suplantar sesiones de usuarios."
        )
    elif "accesible sin autenticación en vivo" in t:
        core = (
            f"QA Studio arrancó tu aplicación en vivo y comprobó que cualquier persona SIN iniciar sesión "
            f"puede entrar a '{functionality_name}' y recibir datos. Es una brecha real de seguridad comprobada."
        )
    elif "error http" in t and "en vivo" in t:
        core = (
            f"Al arrancar tu aplicación en un entorno de pruebas real y abrir '{functionality_name}', "
            "el servidor falló con un error interno (500). Un usuario real vería la pantalla rota o un fallo del sistema."
        )
    elif "sin dependencia de autenticación" in t:
        core = (
            f"Una acción sensible o de borrado ('{functionality_name}') no muestra protección directa de inicio de sesión "
            "en su código. Conviene comprobar que ningún visitante sin permiso pueda ejecutarla o ver esos datos."
        )
    elif "entorno de pruebas incompleto" in t:
        core = (
            "Esto NO es un daño en tu aplicación: significa que la caja de pruebas del auditor todavía no tiene "
            "instalada una herramienta necesaria (por ejemplo Node/Playwright o alguna librería) para correr esa prueba."
        )
    elif "análisis estático de seguridad" in t or "bandit" in t:
        core = (
            "El escáner automático de seguridad encontró patrones en el código que conviene revisar "
            "(como contraseñas o claves fijas y errores silenciados) para confirmar cuáles representan un riesgo real."
        )
    elif "falla en prueba:" in t:
        core = (
            f"Al ejecutar una prueba automática sobre '{functionality_name}', el sistema no respondió como se esperaba "
            f"({actual_result or 'se produjo un error'}). Conviene revisar los pasos de reproducción y el detalle técnico."
        )
    else:
        kind_label = {
            FindingKind.confirmed_bug: "Se comprobó un error de funcionamiento",
            FindingKind.potential_risk: "Se detectó un riesgo preventivo que conviene revisar",
            FindingKind.recommendation: "Se identificó una oportunidad de mejora",
        }.get(finding_kind, "Se registró una observación")
        core = f"{kind_label} en el módulo '{module}': {description}"

    return f"{core} {urgency}".strip()
