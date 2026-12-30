"""
What's new in the app ("Novedades"), newest first.

When you add something people will notice, add an entry AT THE TOP of
CHANGELOG, in the same commit, with the next id. The next time each person
opens the app, a "Novedades" dialog shows them the entries they haven't seen
(only those for their role). They can read them all again from the avatar
menu → Novedades. (The dialog itself is in app/onboarding.py.)

Write for the person using the app, in Spanish: what changed and where to
find it, in one or two short sentences. Leave out fixes nobody would notice.

Each person must only read about what THEIR role can do: set `roles`, and
when the same change looks different from each side (one person assigns a
task, the other receives it), give `text` as a dict of role → text, one
for each role in `roles`.
tests/test_news.py checks that ids go up and dates are valid.
"""
from dataclasses import dataclass
from datetime import date

from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, ROLES

EVERYONE = tuple(ROLES)
ADMINS_AND_MANAGERS = (ROLE_ADMIN, ROLE_MANAGER)


@dataclass(frozen=True)
class Entry:
    id: int            # unique, one more than the entry below it
    day: date          # when it was released
    title: str
    text: str | dict[str, str]  # one text for everyone, or role → its own text
    icon: str = "auto_awesome"  # a Material icon name (fonts.google.com/icons)
    roles: tuple[str, ...] = EVERYONE  # who sees it
    link: tuple[str, str] | None = None  # a button under it: (label, page), e.g. to try it

    def text_for(self, role: str) -> str:
        """What this role reads: its own text, if the entry has one per role."""
        return self.text[role] if isinstance(self.text, dict) else self.text


CHANGELOG: list[Entry] = [
    Entry(20, date(2026, 12, 30), "Salud, más ordenada",
          "Arriba eliges «Tratamientos» o «Suplementos». Cada dolencia guarda ahora los tratamientos que tomaste "
          "para ella: toca «Anexar tratamiento». Las que ya pasaron están aparte, para consultarlas cuando quieras.",
          icon="medical_services", link=("Ir a Salud", "/health")),
    Entry(19, date(2026, 12, 27), "Invita con un enlace",
          "En Usuarios, «Invitar con un enlace» crea un enlace de un solo uso: la persona, por ejemplo un "
          "cuidador, elige su nombre y su contraseña y entra como Familiar.",
          icon="link", roles=(ROLE_ADMIN,), link=("Ir a Usuarios", "/users")),
    Entry(18, date(2026, 12, 27), "Entrada y salida",
          {
              ROLE_ADMIN: "La ama de llaves registra su entrada y su salida en Tareas. Mira sus horas de cada "
                          "semana, y corrige lo que haga falta, en tu menú → «Entradas y salidas».",
              ROLE_MANAGER: "La ama de llaves registra su entrada y su salida en Tareas. Mira sus horas de cada "
                            "semana, y corrige lo que haga falta, en tu menú → «Entradas y salidas».",
              ROLE_HOUSEKEEPER: "En Tareas, toca «Registrar entrada» al llegar y «Registrar salida» al irte. "
                                "Tus horas de cada semana están en tu menú → «Mis horas».",
          },
          icon="schedule", roles=(ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER), link=("Ver las horas", "/shifts")),
    Entry(17, date(2026, 12, 27), "Signos vitales con gráficas",
          "En Salud anota la presión, la glucosa, el peso y la temperatura, tuyos o de quien cuidas, y toca uno "
          "para ver su gráfica. Solo los ven cada persona y quien la cuida.",
          icon="monitor_heart"),
    Entry(16, date(2026, 12, 27), "Cuida a quien no usa la app",
          "En Salud, toca «Agregar a una persona» para llevar las tomas de un niño o un adulto mayor desde tu "
          "cuenta. No necesita la suya, y los avisos de sus tomas te llegan a ti.",
          icon="person_add"),
    Entry(15, date(2026, 12, 27), "Mejor control de tus tomas",
          "En Salud puedes omitir una toma y ver cómo fueron tus últimos 7 días. Anota cuántas "
          "pastillas te quedan y la app te avisa antes de que se acaben. Quien te cuida también puede hacerlo.",
          icon="fact_check"),
    Entry(14, date(2026, 12, 27), "Quién te cuida",
          "En Salud puedes elegir quién te cuida: esa persona ve tus tomas del día, puede marcarlas y "
          "recibe un aviso si una pasa 30 minutos sin marcar. Lo que marcas «Solo para mí» sigue siendo solo tuyo.",
          icon="volunteer_activism"),
    Entry(13, date(2026, 12, 26), "Suplementos aparte",
          "En Salud, las tomas de tus tratamientos médicos van primero y las de tus suplementos "
          "después. Para pasar algo que ya tenías a suplementos, tócalo y elige «Suplemento».",
          icon="spa"),
    Entry(12, date(2026, 12, 19), "Recordatorios de medicinas",
          "En Salud, ponle a cada tratamiento las horas de sus tomas: la app te avisa a cada hora y "
          "en «Tus tomas de hoy» marcas cada una al tomarla. Activa las notificaciones en tu menú.",
          icon="alarm"),
    Entry(11, date(2026, 12, 19), "Salud",
          "Nueva pestaña «Salud»: anota tus tratamientos y dolencias, y mira lo que comparten los "
          "demás. Tú decides qué ve la casa, y tu asistente de IA puede anotarlo por ti con una clave.",
          icon="medical_services", link=("Ver cómo funciona", "/help?tour=salud")),
    Entry(10, date(2026, 12, 19), "Cuentas para la familia",
          "En Usuarios ya puedes crear cuentas de Familiar, para hijos y quienes viven en la casa: "
          "ven las tareas que les asignes, las compras y Salud.",
          icon="family_restroom", roles=(ROLE_ADMIN,)),
    Entry(9, date(2026, 12, 13), "Recorrido guiado por la app",
          "La app te enseña cómo se usa sobre las pantallas de verdad: ilumina cada botón y te "
          "explica para qué sirve. Hazlo completo o por partes desde tu menú → «Cómo usar la app».",
          icon="explore", link=("Hacer el recorrido", "/help?tour=completo")),
    Entry(8, date(2026, 12, 13), "Guía de la app y novedades",
          "¿Dudas sobre cómo se usa algo? Toca tu inicial (arriba a la derecha) → "
          "«Cómo usar la app». Y en «Novedades» verás lo que vaya cambiando.",
          icon="school"),
    Entry(7, date(2026, 12, 13), "Modo oscuro",
          "La app sigue el modo claro u oscuro de tu teléfono. Para fijarlo, "
          "toca tu inicial → Tema.",
          icon="dark_mode"),
    # Who gets which notification: app/services/push_service.py (admins get none)
    Entry(6, date(2026, 12, 8), "Notificaciones",
          {
              ROLE_HOUSEKEEPER: "La app puede avisarte aunque esté cerrada: cuando califican tu "
                                "trabajo y, cada mañana, cuántas tareas tienes. Actívalas en tu "
                                "menú → «Activar notificaciones».",
              ROLE_MANAGER: "La app puede avisarte aunque esté cerrada cuando llega una foto nueva "
                            "para revisar. Actívalas en tu menú → «Activar notificaciones».",
          },
          icon="notifications_active", roles=(ROLE_HOUSEKEEPER, ROLE_MANAGER)),
    Entry(5, date(2026, 12, 8), "Compras más fáciles",
          "Agrega una nota a un producto (⋮), toca uno de «Lo de siempre», dicta con el 🎤 "
          "o comparte la lista por WhatsApp con «Compartir».",
          icon="shopping_cart"),
    Entry(4, date(2026, 12, 8), "Estadísticas",
          "Tu menú → Estadísticas: las tareas hechas a tiempo, la calificación promedio "
          "y lo que más se queda sin hacer.",
          icon="insights", roles=ADMINS_AND_MANAGERS),
    Entry(3, date(2026, 12, 8), "Vista de la semana",
          "En Tareas, toca «Semana» para ver lo que viene en los próximos 7 días.",
          icon="date_range"),
    Entry(2, date(2026, 12, 8), "Días libres",
          "Tu menú → Días libres: marca los días que la ama de llaves no trabaja. "
          "Esos días no hay fotos ni recordatorio.",
          icon="beach_access", roles=ADMINS_AND_MANAGERS),
    Entry(1, date(2026, 12, 8), "Tareas para una persona",
          {
              ROLE_ADMIN: "Al crear o editar una tarea, puedes asignarla a una persona: solo "
                          "aparece en su lista, con la etiqueta «Para ti».",
              ROLE_MANAGER: "Al crear o editar una tarea, puedes asignarla a una persona: solo "
                            "aparece en su lista, con la etiqueta «Para ti».",
              ROLE_HOUSEKEEPER: "Algunas tareas son solo para ti: aparecen en tu lista con la "
                                "etiqueta «Para ti».",
              ROLE_FAMILY: "Algunas tareas son solo para ti: aparecen en tu lista con la "
                           "etiqueta «Para ti».",
          },
          icon="person_pin"),
]


def latest_id() -> int:
    """The id of the newest entry (0 if there are none)."""
    return max((entry.id for entry in CHANGELOG), default=0)


def entries_for(role: str) -> list[Entry]:
    """The entries this role sees, newest first."""
    return [entry for entry in CHANGELOG if role in entry.roles]


def unseen(role: str, seen: int | None) -> list[Entry]:
    """The entries for this role newer than `seen` (the id of the last one they saw)."""
    return [entry for entry in entries_for(role) if entry.id > (seen or 0)]
