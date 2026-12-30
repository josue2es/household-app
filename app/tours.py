"""
The guided tours: what each step lights up and says.

A tour walks over the real pages: each step names a page, the element to
light up (its data-tour key, set with ui_helpers.tour_target) and the text
of the bubble. The tour itself runs in the browser (app/static/tour/tour.js).

Each topic is a short tour of its own (on the "Cómo usar la app" page,
/help). The full tour of a role strings its topics together, between a
welcome and a goodbye; it starts by itself the first time a person opens
the app (app/onboarding.py).

When you change a page, keep its steps in step: tests/test_tours.py fails
when a step names an element no page marks, and the browser tests walk
every role's full tour.
"""
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from nicegui import app, ui

from app.auth import home_page
from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER


@dataclass(frozen=True)
class Step:
    page: str | None      # the page it's on (None: the page the tour is on)
    target: str | None    # the data-tour key of the element to light up (None: just the bubble)
    title: str
    text: str
    tap: bool = False     # the person taps the element to go on (a tab, a toggle...)
    tap_hint: str | None = None  # "Toca «Compras»" (default: "Tócalo para seguir")
    menu: bool = False    # the element is in the avatar menu, which opens first
    part: str | None = None  # light up only this part of the element (a CSS selector inside it)
    place: str | None = None  # "bottom": the bubble at the bottom of the screen, to show what's below
    missing: str | None = None   # said instead when the element isn't on the page; None skips the step
    next_label: str | None = None
    back_label: str | None = None  # on the first step, the button that leaves


@dataclass(frozen=True)
class Tour:
    key: str
    title: str
    description: str
    icon: str
    steps: tuple[Step, ...]


# ======================================================================
# The topics
# ======================================================================

# ---------- Tareas, as the housekeeper sees them ----------

TASKS = Tour("tareas", "Tus tareas de hoy", "Completar tareas, y las que no tienen día fijo.",
             "checklist", (
    Step("/tasks", "progress", "Tu día de un vistazo",
         "Aquí ves cuántas tareas te faltan hoy. El círculo se va llenando conforme avanzas."),
    Step("/tasks", "task-check", "Completa una tarea",
         "Cuando termines una tarea, toca su círculo y queda hecha. ¿Te equivocaste? Toca «Deshacer» "
         "en la barra que aparece abajo.",
         missing="Hoy no quedan tareas pendientes. Cuando las haya, aparecerán aquí: toca el círculo "
                 "de cada una al terminarla."),
    Step("/tasks", "flexible-tasks", "Tareas sin día fijo",
         "Estas no tienen un día fijo: siguen en tu lista hasta que las hagas, dentro de su semana o "
         "su mes. Las que están por vencer se marcan en color."),
    Step("/tasks", "done-tasks", "Lo que ya hiciste",
         "Las tareas completadas se guardan aquí. Ábrelo para ver quién hizo cada una y a qué hora, "
         "o para reactivar una (↶)."),
))

CLOCK = Tour("horas", "Tu entrada y tu salida", "Registrar a qué hora llegas y te vas.", "schedule", (
    Step("/tasks", "clock-card", "Tu entrada y tu salida",
         "Toca «Registrar entrada» al llegar y «Registrar salida» al irte. En «Ver mis horas» está lo que "
         "trabajaste cada semana. ¿Olvidaste registrar algo? Tu supervisor puede corregirlo."),
))

# Last on Tareas: the photo cards and the rows aren't there in the week view
WEEK = Tour("semana", "La semana", "Lo que viene en los próximos 7 días.", "date_range", (
    Step("/tasks", "week-toggle", "Mira la semana",
         "Toca «Semana» para ver lo que viene en los próximos 7 días.",
         tap=True, tap_hint="Toca «Semana»", part=".q-btn:last-child"),
    Step("/tasks", "week-toggle", "Los próximos 7 días",
         "Aquí ves las tareas de cada día, los días libres y cuándo vencen las que no tienen día "
         "fijo. Para marcar tareas, vuelve a «Hoy».",
         tap=True, tap_hint="Toca «Hoy» para volver", part=".q-btn:first-child", place="bottom"),
))

PHOTOS = Tour("fotos", "Tareas con foto", "Cómo se comprueban 2 tareas al día con una foto.",
              "photo_camera", (
    Step("/tasks", "photo-task", "Tareas con foto",
         "Cada día, 2 tareas se completan con una foto: toca «Tomar foto y completar», se abre la "
         "cámara y fotografías el trabajo terminado. Con eso la tarea queda hecha.",
         missing="Hoy no hay tareas con foto. Cuando las haya, aparecerán arriba de todo en Tareas, "
                 "con un botón «Tomar foto y completar»."),
    Step("/tasks", "photo-task", "¿Salió mal la foto?",
         "Mientras nadie la califique, puedes quitarla (↶) y tomar otra. Cuando el supervisor la "
         "califique, verás sus estrellas aquí mismo y en Evaluaciones."),
))

FEEDBACK = Tour("evaluaciones", "Tus evaluaciones", "Las estrellas y los comentarios de tu trabajo.",
                "star_rate", (
    Step(None, "nav-feedback", "Tus evaluaciones",
         "Aquí llegan las calificaciones de tus fotos. Un número rojo en la pestaña avisa que hay "
         "algo nuevo.",
         tap=True, tap_hint="Toca «Evaluaciones»"),
    Step("/feedback", "feedback-average", "Tu promedio",
         "El promedio de estrellas de los últimos 30 días.",
         missing="Todavía no tienes evaluaciones. Cuando el supervisor califique tus fotos, "
                 "aparecerán aquí con su promedio."),
    Step("/feedback", "feedback-card", "Cada evaluación",
         "Las estrellas y el comentario de cada tarea, de la más nueva a la más vieja. Las que no "
         "habías visto se marcan «Nuevo»."),
))

# ---------- Compras (everyone) ----------

SHOPPING = Tour("compras", "La lista de compras", "Agregar, dictar, marcar lo comprado y compartir.",
                "shopping_cart", (
    Step(None, "nav-groceries", "La lista de compras",
         "La lista es la misma para toda la casa. Vamos a verla.",
         tap=True, tap_hint="Toca «Compras»"),
    Step("/groceries", "grocery-add", "Agrega lo que falta",
         "Escribe un producto y toca +. Mientras escribes te sugiere los que ya se han comprado antes, "
         "con su categoría."),
    Step("/groceries", "grocery-mic", "O díctalo",
         "Toca el micrófono y di, por ejemplo, «leche, huevos y tortillas»: se agregan los tres."),
    Step("/groceries", "grocery-photo", "O tómale una foto",
         "Fotografía un producto y la app reconoce cuál es y en qué categoría va."),
    Step("/groceries", "grocery-usual", "Lo de siempre",
         "Lo que más se compra y no está en la lista. Toca uno para agregarlo."),
    Step("/groceries", "grocery-check", "Marca lo comprado",
         "En la tienda, toca el círculo de cada producto al echarlo al carrito y sale de la lista. "
         "Si fue un error, toca «Deshacer».",
         missing="La lista está vacía. Lo que agregues aparecerá aquí, agrupado por categoría."),
    Step("/groceries", "grocery-options", "Notas y más",
         "En ⋮ puedes agregarle una nota («2 L, sin lactosa»), cambiar su categoría o quitarlo de la "
         "lista."),
    Step("/groceries", "grocery-share", "Compártela",
         "Envía la lista por WhatsApp u otra app, ordenada por categoría y con sus notas."),
))

# ---------- Revisión (managers; admins see it too) ----------

REVIEW = Tour("revision", "Revisar el trabajo", "Calificar las fotos y hacer las inspecciones del día.",
              "fact_check", (
    Step(None, "nav-review", "Revisión",
         "Aquí calificas el trabajo de la ama de llaves. El número rojo cuenta lo que espera tu "
         "calificación.",
         tap=True, tap_hint="Toca «Revisión»"),
    Step("/review", "review-day", "Elige el día",
         "Con ‹ › cambias de día. Las calificaciones pendientes se borran 2 días después, así que "
         "no las dejes para luego."),
    Step("/review", "review-pending", "Días por calificar",
         "Si un día anterior aún tiene algo sin calificar, aparece aquí. Tócalo para ir a ese día."),
    Step("/review", "review-photo", "Califica las fotos",
         "Cuando llega la foto de una tarea, ponle de 1 a 5 estrellas y escribe qué faltó, si algo "
         "faltó. Puedes cambiar tu calificación después.",
         missing="Hoy no hay fotos. Cada día se eligen 2 tareas que la ama de llaves completa con una "
                 "foto; aquí aparecerán para que las califiques."),
    Step("/review", "review-inspection", "Tus inspecciones",
         "Revisa estas tareas en persona: toca «Tomar foto de inspección» y califícala. La ama de "
         "llaves no sabe cuáles son hasta que las calificas.",
         missing="Hoy no hay inspecciones. Cada día se eligen 2 tareas para que las revises en "
                 "persona, con una foto y una calificación."),
))

REVIEW_ADMIN = Tour("revision", "Revisión", "Las fotos del día y cómo las calificó el supervisor.",
                    "fact_check", (
    Step(None, "nav-review", "Revisión",
         "Aquí ves las fotos y las inspecciones de cada día, y cómo las calificó el supervisor.",
         tap=True, tap_hint="Toca «Revisión»"),
    Step("/review", "review-day", "Elige el día", "Con ‹ › cambias de día."),
    Step("/review", "review-delete", "Borrar una revisión",
         "Si una revisión pendiente sobra, bórrala con la basura (también se borra su foto). "
         "Si la tarea ya estaba hecha, sigue hecha."),
))

# ---------- Organizing the tasks (admins and managers) ----------

ORGANIZE = Tour("organizar", "Organizar las tareas", "Crear tareas, elegir cada cuánto se repiten y "
                "asignarlas.", "tune", (
    Step(None, "nav-tasks", "Las tareas de la casa",
         "Vamos a Tareas, donde se crean y se organizan.",
         tap=True, tap_hint="Toca «Tareas»"),
    Step("/tasks", "add-task", "Crea una tarea",
         "Con el botón + agregas una tarea nueva. Veamos el formulario.",
         tap=True, tap_hint="Toca +"),
    Step("/tasks/new", "task-frequency", "¿Cada cuánto se repite?",
         "Todos los días, ciertos días de la semana, un día del mes, una sola vez… o «cualquier día» "
         "de la semana o del mes: esas no tienen día fijo y siguen pendientes hasta que se hacen."),
    Step("/tasks/new", "task-assignee", "¿Para quién es?",
         "Déjala para cualquiera, o asígnala a una persona: solo aparecerá en su lista, con la "
         "etiqueta «Para ti»."),
    Step("/tasks/all", "task-row", "Todas las tareas",
         "En «Administrar tareas» (abajo de Tareas, o en tu menú) ves todas, con cada cuánto se "
         "repiten. Toca una para cambiarla; en su ⋮ la borras.",
         missing="Aquí verás todas las tareas, con cada cuánto se repiten. Toca una para cambiarla."),
))

# ---------- Admins and managers: stats and days off ----------

# For admins and managers this is also the tour of the avatar menu (MENU is the housekeeper's)
STATS = Tour("estadisticas", "Tu menú: estadísticas y días libres", "Cómo va el trabajo, los días que la "
             "ama de llaves no trabaja, y lo demás de tu menú.", "insights", (
    Step(None, "avatar", "Tu menú",
         "Estadísticas, Días libres y Entradas y salidas están en tu menú, arriba a la derecha.",
         tap=True, tap_hint="Toca tu inicial"),
    Step(None, "account-menu", "Tu menú",
         "Desde aquí abres Estadísticas, Todas las tareas, Días libres y Entradas y salidas (las horas de la ama de llaves). También activas las "
         "notificaciones, cambias entre modo claro y oscuro, y vuelves a ver esta guía o las "
         "novedades.", menu=True),
    Step("/stats", "stats-kpis", "Estadísticas",
         "Las tareas hechas a tiempo en las últimas 4 semanas (y si mejoró), y la calificación "
         "promedio. Más abajo, gráficas por semana: toca una barra para ver el detalle.",
         missing="Aquí verás qué parte de las tareas se hace a tiempo, la calificación promedio y "
                 "gráficas por semana. Aparecen después del primer día con tareas."),
    Step("/stats", "stats-skipped", "Lo que más se queda sin hacer",
         "Las tareas que más se quedaron sin hacer en los últimos 30 días."),
    Step("/days-off", "days-off-calendar", "Días libres",
         "Toca los días que la ama de llaves no trabaja. Esos días no se sortean fotos, no se manda "
         "el recordatorio y no cuentan en las estadísticas."),
))

# ---------- Admins: accounts ----------

USERS = Tour("usuarios", "Usuarios", "Crear las cuentas de la casa y cambiar sus contraseñas.", "group", (
    Step(None, "nav-users", "Usuarios",
         "Aquí se manejan las cuentas de la casa.",
         tap=True, tap_hint="Toca «Usuarios»"),
    Step("/users", "users-add", "Crea una cuenta",
         "Crea la cuenta del supervisor, de la ama de llaves o de un familiar (hijos y quienes "
         "viven en la casa): su nombre, su rol, un color y una contraseña."),
    Step("/users", "users-options", "Cambia una cuenta",
         "En el ⋮ de cada cuenta cambias su contraseña o su rol, o la desactivas: ya no podrá entrar, "
         "pero su historial se guarda."),
))

# ---------- Salud (everyone) ----------

HEALTH = Tour("salud", "Tu salud", "Tus tratamientos, dolencias y signos vitales, quién los ve, y tu agente.",
              "medical_services", (
    Step(None, "nav-health", "Salud",
         "Aquí llevas tus tratamientos médicos, suplementos y dolencias, y ves lo que comparten los demás de la casa.",
         tap=True, tap_hint="Toca «Salud»"),
    Step("/health", "health-mine", "Lo tuyo",
         "Arriba cambias entre tratamientos y suplementos. Anota cada uno con su dosis y sus horas: la app te "
         "avisa, y aquí marcas cada toma, o la omites. Anota también lo que sientes y qué tomaste para eso, y tu "
         "presión, glucosa, peso o temperatura para ver su gráfica. Toca un tratamiento para cambiarlo, o para "
         "marcar que ya terminó: no se borra."),
    Step("/health", "health-hide", "Tú decides quién lo ve",
         "La casa ve lo tuyo, menos lo que marques «Solo para mí» al anotarlo. Activa esto para "
         "ocultarlo todo. Solo tú puedes cambiar lo tuyo. Debajo puedes elegir quién te cuida: verá "
         "tus tomas y mediciones, podrá anotarlas y le avisamos si una queda sin marcar."),
    Step("/health", "health-agent", "Tu agente",
         "Crea una clave para que tu asistente de IA anote aquí lo que le cuentes. Lo que él "
         "escribe lleva la etiqueta «Agente»."),
))

# ---------- The avatar menu (everyone) ----------

MENU = Tour("menu", "Tu menú", "Notificaciones, modo oscuro, esta guía y las novedades.",
            "account_circle", (
    Step(None, "avatar", "Tu menú",
         "Toca tu inicial, arriba a la derecha, para abrir tu menú.",
         tap=True, tap_hint="Toca tu inicial"),
    Step(None, "account-menu", "Tu menú",
         "Activa las notificaciones para que la app te avise aunque esté cerrada, cambia entre modo "
         "claro y oscuro, vuelve a ver esta guía o mira las novedades.", menu=True),
))

# Each role's topics, in the order of its full tour.
TOPICS: dict[str, list[Tour]] = {
    ROLE_HOUSEKEEPER: [CLOCK, TASKS, PHOTOS, WEEK, SHOPPING, FEEDBACK, HEALTH, MENU],
    ROLE_MANAGER: [REVIEW, ORGANIZE, SHOPPING, HEALTH, STATS],
    ROLE_ADMIN: [ORGANIZE, REVIEW_ADMIN, USERS, SHOPPING, HEALTH, STATS],
    ROLE_FAMILY: [TASKS, WEEK, SHOPPING, HEALTH, MENU],
}

FULL = "completo"  # the key of the full tour


def topics(role: str) -> list[Tour]:
    return TOPICS.get(role, TOPICS[ROLE_HOUSEKEEPER])


def full_tour(user: dict) -> Tour:
    """Every topic of the person's role, after a welcome and before a goodbye."""
    role = user.get("role", ROLE_HOUSEKEEPER)
    welcome = Step(
        home_page(role), None, f"¡Hola, {user.get('name', '')}!",
        "Te enseño la app sobre las pantallas de verdad: voy a iluminar cada botón y a explicarte "
        "para qué sirve. Tarda unos 3 minutos, y puedes salir cuando quieras con ✕.",
        next_label="Empezar", back_label="Ahora no",
    )
    goodbye = Step(
        None, None, "¡Listo!",
        "Ya conoces la app. Si quieres repasar algo, abre tu menú → «Cómo usar la app»: ahí está "
        "este recorrido y cada parte por separado.",
        next_label="Terminar",
    )
    steps = [welcome] + [s for topic in topics(role) for s in topic.steps] + [goodbye]
    return Tour(FULL, "Recorrido completo", "Toda la app, paso a paso.", "explore", tuple(steps))


def find(user: dict, key: str) -> Tour | None:
    """The full tour or one of the role's topics, by key."""
    if key == FULL:
        return full_tour(user)
    return next((t for t in topics(user.get("role")) if t.key == key), None)


def start(tour: Tour) -> None:
    """Start the tour in this browser (it goes to the first step's page if needed)."""
    steps = [{k: v for k, v in asdict(s).items() if v not in (None, False)} for s in tour.steps]
    data = json.dumps({"name": tour.key, "steps": steps}, ensure_ascii=False)
    ui.run_javascript(f"window.hogarTour && window.hogarTour.start({data})")


# ======================================================================
# Serving the tour's script
# ======================================================================

SCRIPT_DIR = Path(__file__).parent / "static" / "tour"


def setup() -> None:
    """Load the tour's script on every page. Call once before ui.run()."""
    app.add_static_files("/tour", SCRIPT_DIR)
    # The file's date in the address: phones fetch it again when it changes
    version = int((SCRIPT_DIR / "tour.js").stat().st_mtime)
    ui.add_head_html(f'<script src="/tour/tour.js?v={version}" defer></script>', shared=True)
