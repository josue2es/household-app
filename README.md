# Household App

A mobile-first web app for managing household chores and the grocery shopping list. Designed to be used from a phone, either in the browser or [installed as an app](#installing-the-app-pwa) on the home screen.

Four kinds of users share it: admins, a manager (supervisor) who reviews the housekeeper's work, the housekeeper, who proves part of her work with photos every day, and family members (children and others who live in the house). Each person also keeps track of their medical treatments, supplements and ailments on **Salud**, which their own AI agent can update. See [Roles](#roles).

**Website** (in Spanish, with screenshots): `docs/index.html`. See [Website](#website).

Built with Python, [NiceGUI](https://nicegui.io/), and SQLite. Deployed via Docker.

---

## Features

### Logging in

Tap your name, then type your password. Each phone remembers who logged in last and selects them next time, so usually only the password is needed. To log out, tap your avatar (top right) and then **Cerrar sesión**.

After 5 wrong passwords in 15 minutes, that person can't log in from that phone (or network) for 15 minutes, so nobody can find a password by trying many. The app warns when 2 attempts are left. Other people can still log in from the same phone. (Behind [Caddy](#https-with-caddy-and-cloudflare), the visitor's address comes from the `X-Forwarded-For` header Caddy adds.)

### Tareas (Chores)

Track recurring and one-off household tasks. The dashboard shows only what is due today, divided into two sections:

- **Pendientes (Hoy)** — tasks tied to a specific date or day of the week/month.
- **Pendientes (Libre)** — flexible tasks with no fixed day; they appear every day until completed within their period.

At the top, a card greets the user and shows how much of today's work is done (e.g. `2/6`; tasks without a fixed day are counted apart).

**Hoy | Semana** at the top switches to the next 7 days: the daily chores once, then each day's other fixed-day tasks (days off marked), and when each flexible task is due. Tasks are ticked off in **Hoy**.

Tap the circle to complete a task. A bar with **Deshacer** shows for a few seconds in case it was a mistake. Completed tasks are folded under **Completadas hoy** at the bottom; open it to see who did each one and when, and to reactivate one (↶).

Above them, **Con foto de comprobación** lists the day's [photo tasks](#daily-photo-checks): these are completed by taking a photo instead of tapping the circle.

Admins and managers can add tasks (the **+** button); the housekeeper can't. **Administrar tareas** (at the bottom of **Tareas**, or in the avatar menu) lists every task with when it repeats: tap one to change it, or use its ⋮ menu to delete it. A deleted task disappears from the lists, together with its unrated reviews; what was already done stays in the history.

A task can be **assigned to a person** (*Asignada a* in the task's form). Then it only appears on that person's list, with a *Para ti* label; unassigned tasks appear for everyone. Admins and managers always see all tasks, each with the name of the person it's for.

#### Frequency types

| Type | Description |
|---|---|
| `Diario` | Appears every day |
| `Semanal (día específico)` | Appears on one chosen weekday |
| `Días específicos de la semana` | Appears on a set of chosen weekdays |
| `Mensual (día específico)` | Appears on a specific day of the month |
| `Una sola vez` | Appears on a single date, then never again |
| `Semanal (cualquier día)` | Appears every day until completed once this week (Mon–Sun) |
| `Mensual (cualquier día)` | Appears every day until completed once this calendar month |
| `Bimestral (cualquier día)` | Appears every day until completed once in the current two-month block (Jan–Feb, Mar–Apr, …) |
| `Cada X días` | Appears every day; once completed, disappears for exactly X days then reappears |

Every completion is recorded in the database with a timestamp and the user who did it, giving a full audit trail.

---

### Several families on one server

One installed server can serve several families (the code calls them *households*). Each has its own people, tasks, photos, shopping list and health information, and never sees another one's. Nothing changes while there's only one.

- **Add one** with the [Admin CLI](#households): it asks for the family's name and its first admin's name and password. There's no open sign-up, because each family means keeping other people's health information. That admin adds the rest on **Usuarios**, as always.
- **Logging in.** With more than one family, the login page no longer shows everybody's names: each family has its own link (`/casa/<code>`), which a phone opens once and then remembers, also after logging out. Admins find it on **Usuarios** → **Enlace de la casa**. A phone that hasn't opened it is asked for the link or code. In the iPhone's installed app, which doesn't share what Safari remembers, paste it there. Whoever has the link sees the family's names, but still needs a password.
- **AI agents** use [personal keys](#two-kinds-of-keys), which only reach their person's family. The shared key (`MCP_API_KEY`) is the first family's.
- **Reminders** are sent family by family; if one fails, the others still get theirs. All families share `LOCAL_TZ` (see [Timezone](#timezone)) and the settings in `.env`, including the Gemini key.
- **Backups** hold every family together. Whoever runs the server can read all of it, private entries included: tell the other families so.

How they're kept apart: every row has a `household_id`, and `app/household_scope.py` adds "only this household's" to every query, in a single place. `get_db()` takes the household from the person logged in, `get_db(household_id)` from the code, and with neither it raises an error instead of showing everything. A new table must inherit `InHousehold` (`tests/test_households.py` checks it). Raw SQL is refused, and code that runs in another thread must be wrapped with `in_this_household`.

### Roles

Every user has one of four roles. It decides which tabs they see at the bottom and which pages they can open (any other page sends them back to their own start page).

| Role | Shown as | Tabs | Can |
|---|---|---|---|
| `admin` | Administrador | Tareas, Revisión, Compras, Salud, Usuarios | See everything the housekeeper and the manager do (on Revisión they can't rate, but can delete pending checks); create and manage manager, housekeeper and family accounts; add, edit, assign and delete tasks; see and correct the [working hours](#entradas-y-salidas-working-hours) |
| `manager` | Supervisor | Revisión, Tareas, Compras, Salud | Rate the housekeeper's photos, inspect 2 more tasks a day with their own photo, comment; add, edit, assign and delete tasks; see and correct the working hours |
| `housekeeper` | Ama de llaves | Tareas, Compras, Evaluaciones, Salud | Do the chores, prove 2 of them with a photo each day, read the manager's ratings and comments, record when they arrive and leave |
| `family` | Familiar | Tareas, Compras, Salud | Do the tasks assigned to them (they don't see the unassigned ones, which are the housekeeper's chores, nor her photo tasks) |

Everyone uses **Salud** and the shopping list.

The Spanish names are in `ROLE_LABELS` in `app/models.py`.

**Usuarios** (admins): create a manager, housekeeper or family account (name, role, color, password), and from each account's ⋮ menu change its password, switch it to another of those roles, or deactivate it. A deactivated user can't log in (and is logged out right away), but their history is kept; they can be activated again. Admin accounts are managed only with the [Admin CLI](#admin-cli), so nobody can lock the admins out from the web.

**Invitar con un enlace** (admins, on **Usuarios**) makes a link for someone to create their own account, for example an outside caregiver: they open it, choose their name and password, and enter as *Familiar* (an admin can change the role later). The link works once, expires after 3 days, can be cancelled from the same page, and stops working if the admin who made it is deactivated or stops being an admin. Only its hash is stored, so it's shown just once. It uses the address the admin has the app open on: make it from the public one, not from a local IP. (`app/services/invite_service.py`, `app/pages/invite_page.py`)

Users that existed before roles were added became admins automatically on the first start of this version.

---

### Daily photo checks

Each day, the first time a housekeeper opens the app, 4 of the day's tasks are drawn at random from those with a fixed day (`Diario`, `Semanal (día específico)`, `Días específicos`, `Mensual (día específico)`, `Una sola vez`; flexible "any day" tasks are never drawn, since they may not be planned for today; neither are tasks assigned to an admin or a manager):

- **2 photo tasks** — the housekeeper sees them at the top of **Tareas** and completes them with **Tomar foto y completar**, which opens the phone's camera directly (no gallery, so the photo is taken on the spot). A task someone already completed that day isn't drawn as a photo task. Until it's rated she can take the photo back (↶) and retake it.
- **2 inspections** — only the manager sees these. They check the task in person, take a photo, and rate it. The housekeeper doesn't know which tasks they are until they are rated.

Nothing is drawn on days no housekeeper opens the app, nor while no housekeeper account exists, so admins and managers never need photos on their own. If fewer than 4 tasks are scheduled for a day, fewer are drawn (photo tasks first).

**Revisión** (managers; admins see it too) shows a day's checks with their photos; ‹ › moves between days. The manager rates each one from 1 to 5 stars, with an optional comment on what was wrong, and can edit it later. A photo task can be rated as soon as its photo arrives, or from the next day on without a photo (to record that it wasn't done). Earlier days that still have something to rate are listed at the top, and the tab's red badge counts what's waiting.

**Pending checks expire.** A check nobody rated is deleted, with its photo, 2 days after its day: one from Monday can still be rated on Tuesday and Wednesday, and is gone on Thursday. Rated checks are kept. This runs when the app starts and then every hour (`PENDING_KEEP_DAYS` in `app/services/check_service.py`). Admins can also delete a pending check right away with the trash icon on its card on **Revisión**; if the housekeeper already did the task, it stays completed. A day's checks are drawn only once (the `check_draws` table remembers it), so deleting them doesn't bring new ones.

**Evaluaciones** (housekeeper) lists the ratings and comments of the last 60 days, newest first, plus the 30-day average. New ones are marked *Nuevo* and counted on the tab's badge until she opens the page; an edited review counts as new again. Today's ratings also appear on her photo tasks in **Tareas**.

**Días libres** (admins and managers, from the avatar menu): tap the days the housekeeper doesn't work on a calendar. On a day off no checks are drawn, the morning reminder isn't sent, the day doesn't count as missed in the stats, and **Tareas** says so (*Hoy es tu día libre*). Marking a day off after that day's checks were drawn leaves them as they are (an admin can delete them).

Photos are shrunk to at most 1600 px and saved as JPEG (a few hundred KB each) in `data/photos/<date>/`, so they are kept with the database and included in the Docker volume. Only logged-in users can open them, and the housekeeper can't open an inspection's photo before it's rated.

If several housekeepers have accounts, they share the same daily checks and feedback (tasks belong to the household, not to a person).

---

### Entradas y salidas (Working hours)

The housekeeper taps **Registrar entrada** on **Tareas** when they arrive and **Registrar salida** when they leave (**Deshacer** takes back a tap made by mistake). Several shifts a day are fine, e.g. with a long lunch out. **Mis horas** (avatar menu) shows each week's shifts and the total.

Admins and managers see on **Tareas** who is working now, and in **Entradas y salidas** (avatar menu) everyone's weeks. Tap a shift to correct its times or delete it; **Agregar un turno** notes one that wasn't recorded. A corrected shift says who corrected it, and the housekeeper sees that too, but can't change past times. Family members don't see any of this.

- A shift belongs to the day it started, even if it ends after midnight.
- **A forgotten exit**: 16 hours after an entry without an exit (`MAX_SHIFT` in `app/services/shift_service.py`), the shift is marked *Falta la salida*. It counts no hours until an admin or manager notes the exit, and doesn't stop the next day's entry.
- The time is the server's when the button is tapped, not the phone's. The app doesn't check where the phone is.

Code: `app/pages/shifts_page.py`, `app/services/shift_service.py`.

### Salud (Health)

Each person keeps their **medical treatments** (a medicine with its dose, how often, what it's for, from and until when, and its dose times), their **supplements** (the same fields, for what they take daily on a nutritionist's advice or their own choice) and their **ailments** (what they felt, from and until when, how strong: leve, moderada, fuerte). Like **Tareas**, the page has a switch on top, with two halves:

- **Tratamientos**: today's doses, the last 7 days, the active medical treatments (the finished ones are folded below), then the ailments and the vital signs.
- **Suplementos**: the same for the supplements.

The number next to each one says how many doses are due and not marked yet, so nothing is missed in the half that isn't in sight. The people you care for and the rest of the household follow the switch too. To move an entry to the other half, tap it and choose *Tratamiento médico* or *Suplemento*. Tap one to change it, end it (*Terminar hoy*, *Ya pasó*) or delete it.

**Ailments and what was taken for them.** The ones still going (*Activa*) are under **Dolencias activas**; the ones that are over (*Ya pasó*) are apart, under **Dolencias pasadas**. Each shows the treatments prescribed or taken for it, with their dose, how often and dates, so a past ailment still says what helped. **Anexar tratamiento** links one already noted, or adds a new one (with the ailment's dates to start from); both forms can link them too. An ailment can have several treatments and a treatment can be for several ailments; supplements can be linked as well. A private treatment isn't named in a shared ailment, nor the other way round. Entries from before this existed aren't linked: only their owner knows which was for what.

**Doses.** A treatment or supplement can have **dose times** (*Horas de las tomas*: `08:00, 16:00, 24:00`; empty for a medicine taken as needed). Each day it's going, every dose time is listed at the top of its half, under **Tomas de hoy**: tap its circle when you take it, or **Omitir** when you choose not to (↶ undoes either); a dose whose time has come shows *Pendiente*. *Anotar una toma* (in the treatment) logs an extra dose. With **Recordarme a esas horas** on, a [notification](#notifications) arrives at each time the dose isn't marked yet. **Últimos 7 días** shows, for each treatment with dose times, how many doses were taken and how each day went (taken, some missed, missed, skipped); it counts from when the dose times were last set. Doses, and this summary, are only shown to their owner and their caregivers.

**Running out.** With **Cuántas quedan** (tablets, ml…) and **Cuántas por toma** filled in, each dose taken lowers the count (undoing it gives it back). When less than 7 days are left at its dose times (or fewer than 5 doses, without fixed times), and that isn't enough until its end date, the treatment shows *Se acaba* and one [notification](#notifications) goes out. After buying more, change **Cuántas quedan** to the new total. Caregivers see and update the count too, and get the notification.

**Vital signs.** **Anotar una medición** notes a blood pressure (mmHg), glucose (mg/dL, fasting or after a meal), weight (kg or lb) or temperature (°C), with its date and time. **Salud** shows the last one of each with a small line; tap it for its chart (30 days, 3 months, 1 year or everything) and the list of readings, to change or delete them. If weights were noted in both units, the chart uses the last one's. Like the doses, they're only shown to their owner and their caregivers, never to the household; one marked **Solo para mí** isn't shown to the caregivers either. Caregivers can note readings too, and change or delete the ones they noted (all of them, for someone without an account). The app only refuses impossible numbers: it doesn't say whether a reading is normal.

**Who sees what.** The household sees everyone's entries, except:

- an entry marked **Solo para mí** (private): only its owner sees it, admins included;
- everything of a person who turns on **Ocultar mi información a los demás**.

**Caregivers.** Under **Quién te cuida**, a person names who looks after them (a child's parent, an older adult's relative). Each caregiver:

- sees the person's treatments, supplements and ailments, even if the person hides them from the household, except the ones marked **Solo para mí**;
- sees the person's doses of the day and their last 7 days on their own **Salud**, and can mark, skip or undo them (the page says who marked each one) and note an extra dose;
- sees how many units are left of each treatment, and can update the count;
- sees the person's vital signs with their charts, and can note new ones;
- gets a [notification](#notifications) when a dose isn't marked 30 minutes after its time, and when a treatment is running out.

Apart from marking or skipping doses, updating how many units are left and noting vital signs, caregivers can't add, change or delete the person's entries. Only the person can name a caregiver: an admin can't do it for them, since that would open their health information without their knowing. The person or the caregiver can end it at any time.

**People who don't use the app.** Under **A quién cuidas**, anyone (any role) can tap **Agregar a una persona** to add a child or an older adult with just a name: a *profile*, with no login or password. Whoever adds them becomes their caregiver, and a profile's caregivers do everything for it: add, change and delete its treatments, supplements and ailments, mark its doses, rename it, choose other caregivers, or put it away. They also get the reminder at each dose time, and the alert if it isn't marked. The household doesn't see a profile's entries unless a caregiver ticks **La casa también puede ver su información**. Profiles don't appear on the login page and can't be given tasks or agent keys. On **Usuarios** an admin sees their names, can reactivate one that was put away, and can give one an account by creating a password: from then on that person manages their own entries, and their caregivers keep only what's described above. A profile always keeps at least one caregiver; if the last one's account is deactivated, only that password opens it again.

Only the owner can change their entries (a profile's caregivers, theirs), in the app or through **their own agent** (below). The page follows changes made elsewhere, like the other pages. Entries the agent wrote carry an *Agente* label.

**Your agent.** At the bottom of **Salud**, **Crear una clave** makes a personal key for the person's AI agent (shown once; only its hash is stored). With it, the agent connects to the [MCP server](#mcp-server-ai-agent-access) as that person: it reads and updates only their health information (not that of the people they care for), and can only do what their role can do in the app. A key stops working when it's removed from that list, when it's revoked with the [Admin CLI](#agent-keys), or when its person is deactivated.

Code: `app/pages/health_page.py`, `app/pages/vitals_page.py`, `app/services/health_service.py`, `app/services/vitals_service.py`, `app/services/agent_key_service.py`.

### Notifications

Hogar can alert phones even when the app is closed:

| Who | When | Message |
|---|---|---|
| Managers | The housekeeper sends a proof photo | *Nueva foto para revisar — Rosa terminó «Sacar la basura»* |
| Housekeepers | A check is rated (or a rating is edited) | *Nueva evaluación ★★★★☆ — «Sacar la basura»: comment* |
| Housekeepers | Every morning at `PUSH_REMINDER_HOUR` (8 a.m.), except on days off | *Buenos días — Hoy tienes 6 tareas* |
| Anyone | At each [dose time](#salud-health) of their treatments, if the dose isn't marked yet (checked every minute; skipped if more than 30 minutes late, e.g. the app or the phone was off) | *Hora de tu medicina: Losartán 50 mg — 1 tableta · toma de las 08:00*. For a supplement, *Hora de tu suplemento: …*. For a private one of either kind, no name: *Hora de tu medicina — Tienes una toma de las 08:00* |
| Caregivers of [someone who doesn't use the app](#salud-health) | At each of that person's dose times, under the same conditions | *Tomás: hora de su medicina — toma de las 08:00. Márcala en Salud cuando la tome.* With the medicine's name only if the household can see the profile |
| [Caregivers](#salud-health) | A dose of someone in their care isn't marked 30 minutes after its time (once per dose; skipped if more than 2 hours late). Never about a private treatment | *Leo: toma sin marcar — Losartán 50 mg · toma de las 08:00. Revisa si ya la tomó y márcala en Salud.* Without the medicine's name if the person hides their health information |
| Anyone, and their caregivers | One of their treatments is [running out](#salud-health): once, between `PUSH_REMINDER_HOUR` and 9 p.m., until it's refilled | *Se acaba tu medicina: Losartán 50 mg — Quedan 6 (6 días). Al comprar más, anótalo en Salud.* For a private one, no name, and caregivers aren't told. To a caregiver: *Leo: se acaba su medicina Losartán 50 mg* |

Each person turns them on **on each phone**: avatar menu → **Activar notificaciones** (the phone asks for permission and a test notification arrives). Tap it again to turn them off on that phone; logging out turns them off too. Tapping a notification opens the page it's about.

Requirements: the app must be opened over **HTTPS** (see [Caddy](#https-with-caddy-and-cloudflare)); on an **iPhone**, notifications only work in the [installed app](#installing-the-app-pwa) (iOS 16.4 or later), so install it first. The app makes its own key pair on first start (`data/vapid_private.pem`, included in the [backups](#backups)); there's nothing to configure, but set `PUSH_CONTACT` to your email so the push services can reach you if something's wrong. (`app/services/push_service.py`)

### Estadísticas

Admins and managers open **Estadísticas** from the avatar menu:

- **Hechas a tiempo**: the share of the housekeeper's tasks done on their day over the last 4 weeks, and how it changed from the 4 before.
- **Calificación**: the average stars of the last 30 days.
- **Tareas hechas por semana** (the last 8 weeks) and **Calificación promedio por semana**: tap a bar or a point for the details; **Ver los datos** shows the numbers as a table.
- **Las que más se quedan sin hacer**: the chores left undone most often in the last 30 days, e.g. *Limpiar baños — 7 de 14 días*.

What counts: tasks with a fixed day that are unassigned or the housekeeper's, on days that are over, from the day each task was created, not on days off. Flexible tasks have no day to miss, so they aren't counted; neither are deleted tasks. (`app/services/stats_service.py`)

### Installing the app (PWA)

The app is a Progressive Web App: it can be installed on the phone's home screen and then opens full screen, with its own icon, like a native app.

- **Android** (Chrome, Edge, Samsung Internet): a banner offers **Instalar**; tapping it opens the browser's install dialog.
- **iPhone/iPad**: Safari has no install dialog, so the banner explains it: tap Share, then **Agregar a inicio**.

The banner shows on every page (including the login page) until the app is installed; **Ahora no** / **Entendido** hides it for 3 days on that device (`SNOOZE_DAYS` in `app/static/pwa/install.js`). When the server can't be reached, the installed app shows a "Sin conexión" page with a retry button instead of a browser error.

Browsers only offer installation for sites served over **HTTPS** (or `localhost`). Over plain `http://<ip>:8080` Android shows no banner; set up [HTTPS with Caddy](#https-with-caddy-and-cloudflare) for it. The PWA files are in `app/static/pwa/` and are wired up in `app/pwa.py`.

---

### Compras (Grocery list)

A shared shopping list with a smart search field.

- Type to search items already in the catalog (autocomplete). The catalog is sorted by how often each item has been purchased, so frequently bought items appear first.
- Press **+** or the keyboard's Enter key to add the item. Items already on the list aren't added twice.
- If you type a name not in the catalog, Gemini guesses its category and the item is added right away; the bar that confirms it has **Cambiar** in case the guess is wrong. Without `GEMINI_API_KEY` (or if Gemini fails), a dialog asks for the category instead.
- **Dictate** with the 🎤 in the field (on phones and browsers that recognize speech; it needs HTTPS): say *«leche, huevos y tortillas»* and each one is added. New items get Gemini's category, or *Otros* without it.
- Items are grouped by category on the list, one card per category.
- Tap the circle or the item's name to mark it as purchased (increments its purchase count for future sorting). A bar with **Deshacer** shows for a few seconds in case it was a mistake.
- Use the ⋮ menu to add a **note** to an item for this time (*2 L, sin lactosa*), to change its category, or to remove it without marking it purchased (also with **Deshacer**).
- **Lo de siempre**: a row of the items bought most often that aren't on the list; tap one to add it.
- **Compartir** sends the list, by category and with its notes, through the phone's share menu (WhatsApp, Telegram, a message…); on a computer it opens WhatsApp.
- Tap the 📷 button next to the field to open the phone's camera, take a photo of a product, and let Gemini identify its name and category. A confirmation dialog lets you review/edit both before adding it to the list. Requires `GEMINI_API_KEY` to be configured; without it the button is hidden, and admins see a hint to set it up. If the product can't be identified, a message stays on screen with the reason and a reference code (see [Photo identification problems](#photo-identification-problems)).

#### Categories

| Category | Examples |
|---|---|
| Despensa | Rice, beans, coffee, oil |
| Frescos | Tomatoes, onions, plantains, avocados |
| Carnes y Lácteos | Eggs, cheese, milk, chicken |
| Panadería | Tortillas, French bread, sweet bread |
| Cuidado Personal | Toilet paper, shampoo, toothpaste |
| Limpieza del Hogar | Detergent, broom, dish soap |
| Mascotas | Pet food |
| Otros | Batteries, matches, lightbulbs |

### Live updates

Open pages follow what others do, within a few seconds and without reloading: an item added or bought on another phone appears or disappears on the shopping list, a completed task updates everyone's **Tareas**, and the red counters on the tabs update by themselves. Changes made through the [MCP server](#mcp-server-ai-agent-access) show up too.

**Revisión** is the exception: since the manager may be typing a comment, it shows a **Hay novedades · Actualizar** button instead of redrawing on its own. Nothing redraws while a dialog or a ⋮ menu is open.

(How: each page checks a small summary of its data every 4 seconds and redraws when it changed — `app/live.py`.)

### Dark mode

The app follows the phone's light/dark setting. To pin it, tap your avatar → **Tema: automático / claro / oscuro** (each tap moves to the next). The choice is remembered on that phone, also after logging out. Colors live in `app/theme.py` (Quasar colors) and `app/static/theme.css` (the `body.body--dark` block).

### Recorrido guiado y novedades

**The guided tour** teaches the app on the real screens: it dims the page, lights up one button or card at a time and explains it in a bubble next to it, moving from page to page. Some steps ask the person to do it themselves — *Toca «Semana»*, *Toca «Compras»*, *Toca tu inicial* — and go on when they do; the rest of the page is covered, so nothing is changed by accident. Each role gets its own tour:

| Role | What it shows |
|---|---|
| Ama de llaves | Recording their entry and exit, Tareas (progress, completing a task, flexible tasks, completed ones), photo tasks, the week view, Compras, Evaluaciones, Salud, the avatar menu |
| Supervisor | Revisión (days, rating photos, inspections), creating and organizing tasks, Compras, Salud, Estadísticas and Días libres |
| Administrador | Organizing tasks, Revisión, Usuarios, Compras, Salud, Estadísticas and Días libres |
| Familiar | Tareas, the week view, Compras, Salud, the avatar menu |

It starts by itself the first time a person opens the app (**Ahora no** skips it). Afterwards, avatar menu → **Cómo usar la app** (`/help`) has the whole tour and each part on its own (*La lista de compras*, *La semana*…). When an element isn't on the page that day (no photo tasks, an empty list), the step explains what would be there, or is skipped. ✕ or Escape leaves the tour.

**Novedades** lists what changed in the app, newest first. When there's something a person hasn't seen (for their role), it opens by itself on their next page, with the new entries marked *Nuevo*; it's always in the avatar menu → **Novedades** and on `/help`. An entry can have a button that takes you to try it (the tour's entry starts the tour).

What each person has seen is kept in the database (`users.news_seen`), so it follows them to any phone and survives logging out. Someone taking the tour for the first time doesn't get the older news on top of it.

**Adding news** — when you add something people will notice, add an entry at the top of `CHANGELOG` in `app/changelog.py`, in the same commit:

```python
Entry(10, date(2027, 1, 15), "Recetas",
      "Nueva pestaña Recetas: guarda las comidas de la semana.",
      icon="restaurant", roles=EVERYONE, link=("Ver recetas", "/recipes")),
```

The id is one more than the entry below it; `roles` can be `EVERYONE`, `ADMINS_AND_MANAGERS` or a tuple of roles; the icon is any [Material icon](https://fonts.google.com/icons) name; `link` is optional. `tests/test_news.py` fails if the ids or dates are out of order.

**Keeping the tour in step with the pages** — the steps are in `app/tours.py`. Each step names its page, the element it lights up and its text:

```python
Step("/groceries", "grocery-share", "Compártela",
     "Envía la lista por WhatsApp u otra app, ordenada por categoría y con sus notas."),
```

The page marks that element with `tour_target(element, "grocery-share")` (from `app/ui_helpers.py`). Other options: `tap=True` (the person taps it to go on), `missing="…"` (said when the element isn't there; without it the step is skipped), `part=".q-btn:last-child"` (light up only part of it), `place="bottom"` (the bubble at the bottom, to show what's below). When you add a feature, add its steps; when you rename or remove a marked element, update its steps. `tests/test_tours.py` fails when a step names an element no page marks, or a page a role can't open, and the browser tests (`e2e/test_tours.py`) walk every role's whole tour. The tour itself runs in the browser: `app/static/tour/tour.js`.

---

## Tech stack

| Layer | Technology |
|---|---|
| UI framework | [NiceGUI](https://nicegui.io/) 3 (Python, renders Quasar/Vue in the browser) |
| ORM | SQLAlchemy 2.1, with [Alembic](https://alembic.sqlalchemy.org/) migrations (`app/migrations/`) |
| Database | SQLite (single file at `data/household.db`) |
| Auth | bcrypt password hashing + NiceGUI browser session storage |
| Vision AI | Google Gemini API (`gemini-3-pro-preview`) — identifies grocery items from a photo |
| Photos | [Pillow](https://python-pillow.org/) — shrinks the task photos before saving them |
| Installable app | Web app manifest + service worker (`app/pwa.py`, `app/static/pwa/`) |
| Look and feel | Colors and button defaults in `app/theme.py`, shared styles in `app/static/theme.css`, layout (header, bottom nav, building blocks) in `app/ui_helpers.py` |
| Dependencies | [uv](https://docs.astral.sh/uv/) — declared in `pyproject.toml`, pinned in `uv.lock`; used both locally and in the Docker image |
| Deployment | Docker + Docker Compose, or systemd services (`deploy/`) |
| Tests | [pytest](https://pytest.org/) for the app's rules, [Playwright](https://playwright.dev/python/) for the browser flows, [Ruff](https://docs.astral.sh/ruff/) for mistakes; run on every pull request by GitHub Actions |

---

## Running the app

### With Docker (recommended)

```bash
# Build and start
docker compose up -d --build

# View logs
docker compose logs -f

# Stop
docker compose down
```

The app will be available at **http://localhost:8090** (`docker-compose.yml` maps host port 8090 to the container's port 8080).

The SQLite database is stored in `./data/household.db` on the host (mounted into the container). It persists across container restarts and rebuilds.

### Locally (no Docker)

Local development uses [uv](https://docs.astral.sh/uv/) to manage the Python version, the virtual environment, and dependencies. Install it once by following the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

```bash
# Create .venv with Python 3.12 (from .python-version, same as the Docker image)
# and install the exact dependency versions recorded in uv.lock.
# uv downloads Python 3.12 automatically if it isn't installed.
uv sync

# Start the app
uv run python -m app.main
```

The app will be available at **http://localhost:8080**. To use a different port, set `APP_PORT` in `.env` (see [Configuration](#configuration)).

`uv run` executes the command inside the project's `.venv`, so there is no need to activate the virtual environment first. It also syncs `.venv` with `uv.lock` before running, so after a `git pull` that changed dependencies you don't need to remember to run `uv sync`. Run all commands from the project root.

#### Managing dependencies

Dependencies are declared in `pyproject.toml`, and `uv.lock` records the exact version of every package (including sub-dependencies) so that local installs and the Docker image are identical. Don't edit `uv.lock` by hand; commit both files whenever they change.

| Command | What it does |
|---|---|
| `uv add <package>` | Add a dependency to `pyproject.toml`, update `uv.lock`, and install it |
| `uv remove <package>` | Remove a dependency |
| `uv lock --upgrade-package <package>` | Upgrade one package to the newest version allowed by `pyproject.toml` |
| `uv tree` | Show the dependency tree |

### As a systemd service (Linux, no Docker)

To keep the app running in the background on a Linux machine without Docker (starting on boot and restarting if it crashes), use the two unit files in `deploy/`:

| Unit | Runs | Port |
|---|---|---|
| `household-app.service` | The web app | `APP_PORT` (default 8080) |
| `household-app-mcp.service` | The [MCP server](#mcp-server-ai-agent-access) in SSE mode | `MCP_PORT` (default 8081) |

Both run as your own user from the repo folder in your home directory, and read their settings from the same `.env`.

```bash
# 1. Install uv (then open a new terminal so `uv` is on your PATH)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Get the code and install the dependencies
git clone https://github.com/josue2es/household-app.git ~/household-app
cd ~/household-app
uv sync --locked --no-dev

# 3. Settings: create .env and replace every "change-me" (STORAGE_SECRET,
#    MCP_API_KEY, ...). Add APP_PORT / MCP_PORT for non-default ports.
cp .env.example .env
nano .env
chmod 600 .env   # it holds secrets: readable only by you

# 4. Install both units, filling in your user and this folder
for unit in household-app household-app-mcp; do
  sed -e "s|/home/YOUR_USER/household-app|$PWD|g" -e "s|YOUR_USER|$USER|g" \
    deploy/$unit.service | sudo tee /etc/systemd/system/$unit.service > /dev/null
done

# 5. Start both now and on every boot
sudo systemctl daemon-reload
sudo systemctl enable --now household-app household-app-mcp
```

Then the web app is at `http://<machine-ip>:<APP_PORT>` and the MCP server at `http://<machine-ip>:<MCP_PORT>/sse` (with the `Authorization: Bearer <MCP_API_KEY>` header). The two ports must be different. Don't need the MCP server? Leave `household-app-mcp` out of step 5.

Everyday commands:

| Command | What it does |
|---|---|
| `sudo systemctl status household-app household-app-mcp` | Are they running? Shows the last log lines too |
| `journalctl -u household-app -u household-app-mcp -f` | Follow the logs live (`Ctrl+C` to exit) |
| `sudo systemctl restart household-app household-app-mcp` | Restart, e.g. after editing `.env` |
| `sudo systemctl disable --now household-app household-app-mcp` | Stop them and don't start them on boot anymore |

To update to the latest code:

```bash
cd ~/household-app
.venv/bin/python -m app.backup   # the restart may change the database: keep a copy from before
git pull
uv sync --locked --no-dev
sudo systemctl restart household-app household-app-mcp
journalctl -u household-app -u household-app-mcp --since "5 min ago" | grep "Running upgrade"
```

The last command lists the database [migrations](#database) that were applied; it shows nothing when the update had none.

Don't run `docker compose up` on this machine as well: it's the other way to run the same app, on the same `data/` folder. If you did by mistake, `docker compose down --rmi local` removes its container, network and image, and leaves `data/` and `.env` alone.

If an update changes the files in `deploy/` (or you move the repo folder), repeat steps 4 and 5. The [Admin CLI](#admin-cli) works as usual: `uv run python -m app.admin` from the repo folder.

### HTTPS with Caddy (and Cloudflare)

Both servers speak plain HTTP. To serve them over HTTPS, put [Caddy](https://caddyserver.com/) in front: it gets and renews the certificate for your domain automatically. One hostname is enough for both, because the MCP server only uses the paths `/sse` and `/messages/`, which the web app never uses.

1. In `.env`, make both apps listen only on this machine, so they can't be reached directly over plain HTTP (bypassing Caddy), and set the MCP token:

   ```
   APP_HOST=127.0.0.1
   MCP_HOST=127.0.0.1
   MCP_API_KEY=some-long-random-string
   ```

   Then `sudo systemctl restart household-app household-app-mcp`.

2. Add a site block to your Caddyfile (usually `/etc/caddy/Caddyfile`), using your domain and your `APP_PORT` / `MCP_PORT`:

   ```
   hogar.example.com {
   	# MCP server: the SSE stream and the endpoint clients POST messages to
   	@mcp path /sse /messages/*
   	handle @mcp {
   		reverse_proxy localhost:8081
   	}

   	# Everything else: the web app
   	handle {
   		reverse_proxy localhost:8080
   	}
   }
   ```

   Then `sudo systemctl reload caddy`.

3. The web app is at `https://hogar.example.com`, and MCP clients connect to `https://hogar.example.com/sse` with the `Authorization: Bearer <MCP_API_KEY>` header. Over HTTPS, phones also offer to [install the app](#installing-the-app-pwa).

Keep `/sse` and `/messages/*` at the root of the domain: the MCP server tells clients to send their messages to `/messages/`, so serving it under a prefix such as `/mcp/sse` breaks it. The server pings the stream every 15 seconds, which keeps it open through proxies with idle timeouts (Cloudflare's is 100 seconds).

**With Cloudflare's proxy** (orange cloud) in front of Caddy:
- A separate hostname for the MCP server is optional. If you want one, keep it one level below your domain (`hogar-mcp.example.com`, not `mcp.hogar.example.com`): Cloudflare's free certificate only covers `*.example.com`.
- MCP clients aren't browsers, so Cloudflare's bot protection (Bot Fight Mode, challenges) can block them. If a client gets a 403 or an HTML challenge page, add a WAF custom rule that skips those protections for the paths `/sse` and `/messages/`.

**With Docker** instead of systemd, the containers already listen on `0.0.0.0` inside, so restrict the published ports instead: in `docker-compose.yml`, change them to `"127.0.0.1:8090:8080"` and `"127.0.0.1:8091:8081"`, and point Caddy at `localhost:8090` and `localhost:8091`. (Docker's published ports bypass `ufw`, so a firewall rule alone isn't enough.)

---

## Tests

Two kinds of tests, both run by GitHub Actions on every pull request (`.github/workflows/tests.yml`):

- **Unit tests** (`tests/`) check the app's rules directly: when each frequency type is due, the daily draw, reviews, the shopping list, accounts. Each test gets its own empty database in a temporary folder. They take a few seconds.
- **Browser tests** (`e2e/`) start the real app on a throwaway database filled with demo data (`e2e/seed.py`) and use it in Chromium at phone size: logging in, completing and undoing tasks, photos, the shopping list, reviews. Screenshots of failed tests are saved in `e2e-artifacts/`.

```bash
uv run pytest                        # unit tests
uv run ruff check app tests e2e      # mistakes: unused imports, undefined names, ...

uv run playwright install chromium   # once: download the browser for the browser tests
uv run pytest e2e                    # browser tests
```

Neither touches your real `data/` folder.

---

## Website

`docs/index.html` is a one-page site, in Spanish, that presents the app to someone who hasn't used it. It's plain HTML and CSS with no build step: edit the file and open it in a browser.

**Publishing it** with GitHub Pages, once: in the repository, **Settings → Pages → Deploy from a branch**, branch `main`, folder `/docs`. After that, every change merged into `main` is published at `https://josue2es.github.io/household-app/`. Everything in `docs/` becomes a public page, including `docs/arquitectura/`.

**Its screenshots** (`docs/img/`) are of the real app with a made-up family. When a page changes its look, take them again:

```bash
uv run playwright install chromium   # once
uv run python e2e/site_screenshots.py
```

---

## Configuration

| Environment variable | Default | Description |
|---|---|---|
| `STORAGE_SECRET` | `dev-secret-change-me` | Secret used to sign NiceGUI browser sessions. **Change this in production.** |
| `MCP_API_KEY` | *(none)* | Bearer token required to connect to the [MCP server](#mcp-server-ai-agent-access) when it runs in SSE mode (Docker/VPS). Leave unset to run it unauthenticated; it then only accepts requests addressed to `localhost`, so remote clients can't connect. |
| `GEMINI_API_KEY` | *(none)* | Google Gemini API key used to identify grocery items from a photo and to guess the category of new items. Get one at [aistudio.google.com](https://aistudio.google.com/). If unset, the photo button is disabled. |
| `GEMINI_MODEL` | `gemini-3-pro-preview` | Gemini model used to identify products from photos. |
| `APP_HOST` | `0.0.0.0` | Network address the web app listens on when run without Docker. `0.0.0.0` accepts connections from other devices (e.g. your phone on the same Wi-Fi); `127.0.0.1` accepts only this machine, which is what you want [behind Caddy](#https-with-caddy-and-cloudflare). Docker ignores it. |
| `APP_PORT` | `8080` | Port the web app listens on when run without Docker (locally with `uv run python -m app.main`, or as a [systemd service](#as-a-systemd-service-linux-no-docker)). Docker ignores it: the container always uses 8080 inside, and the host port (8090) is set in `docker-compose.yml`. |
| `MCP_HOST` | `0.0.0.0` | Network address of the MCP server in SSE mode when run without Docker. Set `127.0.0.1` [behind Caddy](#https-with-caddy-and-cloudflare). Docker ignores it. |
| `DATA_DIR` | `data/` in the project | Folder with the database and the photos, when run without Docker. Docker ignores it: the container always uses its `data/` volume. |
| `BACKUP_DIR` | `data/backups` | Folder for the [nightly backups](#backups). With Docker, mount a folder and set it in `docker-compose.yml`. |
| `BACKUP_KEEP` | `14` | How many nightly database copies to keep. |
| `BACKUP_HOUR` | `3` | Local hour (0–23) of the nightly backup. |
| `PUSH_CONTACT` | `mailto:hogar@example.com` | Your email (`mailto:you@example.com`), sent with each [notification](#notifications) so the push services can contact you about problems. |
| `PUSH_REMINDER_HOUR` | `8` | Local hour (0–23) of the housekeeper's morning reminder. |
| `MCP_USER_KEY` | *(none)* | stdio mode only: a person's own agent key (made on **Salud** or with the Admin CLI), so the agent the MCP client launches acts as that person. Unset: the household's agent. SSE mode reads each request's `Authorization` header instead. |
| `MCP_PORT` | `8081` | Port of the [MCP server](#mcp-server-ai-agent-access) in SSE mode when run without Docker (the `household-app-mcp` systemd service). Must differ from `APP_PORT`. Docker ignores it: the host port (8091) is set in `docker-compose.yml`. |

Set them in a `.env` file at the project root (copy `.env.example` to start). Both ways of running the app read it: Docker Compose passes the values into the container, and a local run loads the file at startup. A variable already set in your shell takes priority over `.env`.

```
STORAGE_SECRET=some-long-random-string
MCP_API_KEY=some-long-random-string
GEMINI_API_KEY=your-gemini-api-key
APP_PORT=8085
```

### Backups

Every night (at `BACKUP_HOUR`, 3 a.m. by default) the app saves a backup in `BACKUP_DIR`:

- `household-YYYY-MM-DD-HHMM.db`: a complete copy of the database, taken safely even while the app is in use. The newest 14 are kept (`BACKUP_KEEP`).
- `photos/`: the task photos. New ones are added each night; photos deleted from the app stay in the backup.
- `vapid_private.pem`: the key for [notifications](#notifications).

If the server is off at that hour, the backup runs as soon as it starts again. To make one right now:

```bash
uv run python -m app.backup                           # without Docker
docker compose exec household-app python -m app.backup  # with Docker
```

**Keep a copy somewhere else.** By default the backups are in `data/backups`, on the same disk as the data: that protects against mistakes and a damaged database, but not against losing the disk or the server. Point `BACKUP_DIR` to another disk or a NAS, or copy the folder off the server every night, for example to cloud storage with [rclone](https://rclone.org/) (`crontab -e` on the server):

```
30 3 * * * rclone copy /path/to/household-app/data/backups my-cloud:household-backups
```

**To restore** a backup: stop the app, copy the chosen `household-….db` over `data/household.db`, copy `photos/` back into `data/photos/` and `vapid_private.pem` back into `data/` (without it, phones must turn notifications on again), and start the app again. Do a test restore once (on another computer, or in a copy of the project folder) so you know it works before you need it.

### Timezone

The app uses a hardcoded UTC−6 offset to determine which tasks are due today and to display completion times. If your household is in a different timezone, update `LOCAL_TZ` in `app/services/task_service.py`:

```python
LOCAL_TZ = timezone(timedelta(hours=-6))  # change -6 to your UTC offset
```

### Photo identification problems

When identifying a photo fails, the app shows a message that stays until you tap **Cerrar**: what went wrong, the technical reason underneath (for example Gemini's own error), and a reference code such as `Ref 4c2513`. The server log has one line per attempt, successful or not, tagged with that same code, so you can look up the details:

```bash
journalctl -u household-app | grep 4c2513          # systemd service
docker compose logs household-app | grep 4c2513    # Docker
```

| Message | What to do |
|---|---|
| El modelo '…' no existe o ya no está disponible | Google renamed or retired the model: set `GEMINI_MODEL` in `.env` to a current one and restart the app |
| La clave GEMINI_API_KEY no es válida o no tiene permiso | Check `GEMINI_API_KEY` in `.env`, or create a new key at [aistudio.google.com](https://aistudio.google.com/) |
| Se agotó la cuota de Gemini | You hit the API's rate or quota limit: wait a moment, or check your plan |
| Gemini no respondió a tiempo | Gemini took more than 60 s: try again |
| La foto no se pudo subir | The browser or a proxy refused the upload; the reason (size, file type or HTTP status) is shown underneath |
| No se reconoció ningún producto en la foto | Not an error: Gemini didn't see a grocery product. Try a closer photo, or type the name |

---

## MCP Server (AI agent access)

Besides the web UI, the app runs a second server that exposes tasks, the shopping list and each person's health information as [MCP](https://modelcontextprotocol.io/) tools, so an AI agent (Claude Desktop, Claude Code, etc.) can read and manage them without opening the browser. Source: `app/mcp_server.py`.

### Two kinds of keys

| Key | Made with | Who the agent is | Can |
|---|---|---|---|
| The household's shared key | `MCP_API_KEY` in `.env` | The household (the first one, if there are [several](#several-families-on-one-server)) | Tasks and groceries, as anyone (it names the `user_name` who does each thing), and reading the working hours. No health information |
| A person's own key (`hogar_…`) | **Salud** → *Crear una clave*, or the [Admin CLI](#agent-keys) | That person | What their role can do in the app: housekeepers and family members can't create or delete tasks, and see the tasks they see in the app. It acts only as that person (`user_name` can be left out). It reads and updates **only that person's** health information |

The agent sends either one as `Authorization: Bearer <key>` (SSE mode). In stdio mode, put a personal key in the `MCP_USER_KEY` environment variable of the server's process (in the client's JSON config, under `"env"`); without it, the agent is the household. A key that was revoked or mistyped is refused.

It supports two transport modes, controlled by the `MCP_TRANSPORT` env var:

| Mode | When it's used | How a client connects |
|---|---|---|
| `stdio` (default) | Local development — the MCP client launches the server itself as a subprocess | Point the client at `uv run --directory /path/to/household-app python -m app.mcp_server` |
| `sse` | Server deployments, alongside the web app — Docker (`start.sh`) or the [`household-app-mcp` systemd service](#as-a-systemd-service-linux-no-docker) | SSE endpoint `http://<host>:8091/sse` with Docker (host port from `docker-compose.yml`), or `http://<host>:<MCP_PORT>/sse` with systemd (default 8081); header `Authorization: Bearer <MCP_API_KEY>` |

In `stdio` mode, `--directory` makes uv switch to the project folder before running, so it finds the project's `.venv` no matter which folder the MCP client starts in. In a client's JSON config this looks like:

```json
{
  "mcpServers": {
    "household-app": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/household-app", "python", "-m", "app.mcp_server"]
    }
  }
}
```

### Available tools

| Tool | Purpose |
|---|---|
| `list_pending_tasks` | Tasks due today (scheduled + flexible); `requires_photo` marks today's [photo tasks](#daily-photo-checks) |
| `list_completed_tasks` | Tasks completed today, with who and when |
| `complete_task(task_id, user_name)` | Mark a task done (refused for photo tasks: those need a photo from the app). With a personal key, `user_name` can be left out |
| `add_task(name, frequency_type, frequency_value, description)` | Create a task (same frequency types as the Admin CLI). Not with a housekeeper's or family member's key |
| `delete_task(task_id)` | Soft-deactivate a task. Not with a housekeeper's or family member's key |
| `get_work_hours(week_of)` | The housekeeper's [entries, exits and hours](#entradas-y-salidas-working-hours) of one week (this one by default). Read only; a housekeeper's key sees only their own, a family member's none |
| `get_shopping_list` | Items currently pending on the shopping list |
| `add_to_shopping_list(item_name, user_name)` | Add an item (new items default to category "Otros") |
| `mark_item_purchased(entry_id)` | Mark an item as bought |
| `remove_from_shopping_list(entry_id)` | Remove an item without marking it purchased |

Health tools (a person's own key only, on their own information):

| Tool | Purpose |
|---|---|
| `get_my_health` | The person's treatments and supplements (told apart by `kind`) and ailments, with their ids, which treatments were for which ailment, and whether they hide them from the household |
| `add_treatment(name, dose, schedule, reason, start_date, end_date, notes, private)` | A new treatment or supplement (see `kind` below); dates as `YYYY-MM-DD` |
| `update_treatment(treatment_id, …)` | Change the fields given (a date given as `""` is cleared) |
| `end_treatment(treatment_id, end_date)` | It's over (today by default); it stays in the history |
| `delete_treatment(treatment_id)` | Remove one entered by mistake |
| `log_ailment(name, started_on, ended_on, severity, notes, private)` | Note an ailment; `severity` 1 mild, 2 moderate, 3 strong (0: not said) |
| `update_ailment(ailment_id, …)` / `end_ailment(ailment_id, ended_on)` / `delete_ailment(ailment_id)` | The same for ailments |
| `set_health_hidden(hidden)` | Hide all of it from the household, or share it again |
| `log_dose(treatment_id, time, day)` | The person took a dose: the one of `time` (`"08:00"`), or an extra one when empty; `day` for one forgotten earlier |
| `skip_dose(treatment_id, time, day)` | The person chose not to take the dose of `time` |
| `undo_dose(dose_id)` | Unmark a dose marked (taken or skipped) by mistake |
| `get_dose_history(treatment_id, days)` | For each day it was going: dose times taken and missed, extra doses; and the totals |
| `log_vital_sign(kind, value, diastolic, unit, measured_at, moment, notes, private)` | Note a `pressure`, `glucose`, `weight` or `temperature`; now by default |
| `get_vital_signs(kind, days)` | The readings of one kind, oldest first |
| `delete_vital_sign(reading_id)` | Remove one noted by mistake |

`add_treatment` and `update_treatment` also take `kind` (`"medical"`, the default, or `"supplement"`), `dose_times` (`"08:00, 20:00"`), `reminders`, `stock` (units left; `-1` stops counting), `units_per_dose` and `ailment_ids` (the ailments it's for). `log_ailment` and `update_ailment` also take `treatment_ids` (what was taken for it). When updating, either list replaces the one there was. `get_my_health` includes `today_doses`.

### Enabling it on a VPS

1. Set `MCP_API_KEY` in `.env` (see [Configuration](#configuration)). It's needed to reach the server from another machine, even if every agent uses a personal key: without it the server only answers `localhost`.
2. `docker compose up -d --build` — this starts the SSE server on container port 8081, published as host port **8091**.
3. Configure your MCP client with the SSE URL `http://<vps-host>:8091/sse` and a key (the shared one, or the person's own) as the `Authorization: Bearer` header.

That URL is plain HTTP, so the token travels unencrypted. On a server reachable from the internet, serve it over HTTPS instead: see [HTTPS with Caddy](#https-with-caddy-and-cloudflare).

If you don't use an MCP client, this server just runs in the background and can be ignored.

---

## Admin CLI

An interactive command-line tool for managing the app's data without going through the web UI. Run it inside the container:

```bash
docker compose exec household-app python -m app.admin
```

Or locally:

```bash
uv run python -m app.admin           # skip mode: existing records are left unchanged
uv run python -m app.admin --update  # update mode: existing records are overwritten on import
```

### Main menu

```
1. Manage users
2. Manage groceries
3. Manage tasks
4. Import grocery items from CSV
5. Import tasks from CSV
6. Export current data to CSV
7. Manage agent keys (MCP)
8. Households (families)
```

With several [families](#several-families-on-one-server), everything here is about one of them at a time, shown under the title: the first one, until you pick another in option 8.

### Households

| Option | Description |
|---|---|
| List households and their login links | Each family's `/casa/<code>` |
| Work with another household | The rest of this tool (users, tasks, CSV import and export...) is about that one |
| Add a household | Its name, and its first admin's name and password |
| Rename a household | The first one is called "Mi casa" until you do |
| Delete a household | Everything it has: people, tasks, photos, shopping list and health information. The first one can't be deleted |

### User management

There is no open sign-up page: people are created here, by an admin on **Usuarios**, or with an invite link. Create the first admin through the CLI; after that, admins can create manager and housekeeper accounts from the **Usuarios** page in the app (admin accounts are always created here):

```
1. Manage users → 2. Create new user
```

You will be prompted for a name, a role (`admin`, `manager`, `housekeeper` or `family` — see [Roles](#roles)), an avatar color, and a password (minimum 6 characters and maximum 72 bytes — accented letters like ñ count as 2 — entered twice for confirmation).

#### User submenu options

| Option | Description |
|---|---|
| List all users | Table of all users with ID, name, role, active (deactivated users can't log in), color, and creation date |
| Create new user | Prompts for name, role, avatar color, and password |
| Change user password | Pick a user and set a new password |
| Edit user | Change name, avatar color and/or role |
| Delete user | Permanently deletes the user, with their health information and agent keys (completion history becomes orphaned). To keep everything, deactivate them from **Usuarios** instead |

### Agent keys

```
7. Manage agent keys (MCP)
```

| Option | Description |
|---|---|
| List agent keys | Every key in use: whose it is, its name, its first characters, when it was made and last used |
| Create a key for a user | Pick a user and name the key; it's printed once (copy it then) |
| Revoke a key | It stops working right away |

People can also make and remove their own keys on **Salud** (see [Salud](#salud-health)).

### Grocery management

```
2. Manage groceries
```

| Option | Description |
|---|---|
| List all groceries | Table sorted by category, showing ID, name, category, and purchase count |
| Add grocery item | Enter name, pick a category, optionally set purchase count |
| Edit grocery item | Change name, category, and/or purchase count |
| Delete grocery item | Permanently removes the item; warns if it is currently on the shopping list |

### Task management

```
3. Manage tasks
```

| Option | Description |
|---|---|
| List all tasks | Table of all active tasks with name, frequency, and description |
| Add task | Enter name, description, and choose frequency type with interactive prompts |
| Edit task | Change name, description, and/or frequency |
| Delete task | Soft-deactivates the task (completion history is preserved) |

When adding or editing a task you will be guided through all frequency options:

```
 1. Diario
 2. Semanal (día específico)        → pick weekday
 3. Días específicos de la semana   → pick one or more weekdays
 4. Mensual (día específico)        → enter day of month
 5. Una sola vez (fecha específica) → enter YYYY-MM-DD date
 6. Semanal (cualquier día)
 7. Mensual (cualquier día)
 8. Bimestral (cualquier día)
 9. Cada X días                     → enter number of days
```

### CSV import — grocery items

```
name,category,purchase_count
Café,Despensa,15
Leche,Carnes y Lácteos,12
```

Valid categories: `Despensa`, `Frescos`, `Carnes y Lácteos`, `Panadería`, `Cuidado Personal`, `Limpieza del Hogar`, `Mascotas`, `Otros`.

### CSV import — tasks

```
name,description,frequency_type,frequency_value
Tender la cama,Cada mañana,daily,
Sacar la basura,Martes y viernes,specific_days,"1,4"
Pagar renta,El día 1 de cada mes,monthly,1
Revisar el jardín,Una vez a la semana,weekly_any,
Cambiar filtro del agua,Cada 60 días,every_x_days,60
```

`frequency_value` depends on `frequency_type`:

| frequency_type | frequency_value |
|---|---|
| `daily` | *(leave empty)* |
| `weekly` | Weekday number: 0 = Monday … 6 = Sunday |
| `specific_days` | Comma-separated weekday numbers, e.g. `1,4` |
| `monthly` | Day of month, e.g. `1` |
| `once` | Date in `YYYY-MM-DD` format |
| `weekly_any` | *(leave empty)* |
| `monthly_any` | *(leave empty)* |
| `bimonthly_any` | *(leave empty)* |
| `every_x_days` | Number of days, e.g. `14` |

### CSV export

Exports three files to a timestamped folder:

```
exports/
  household_export_2026-04-28_10-30-00/
    users.csv
    groceries.csv
    tasks.csv
```

The export format is compatible with the importers, so data can be round-tripped (migrated, backed up, and restored).

---

## Importing CSV files into the Docker container

The container only mounts the `./data` folder. Place your CSV files there and reference them by their container path:

```bash
# On the host, copy the file into the data folder
cp my-tasks.csv ./data/

# Then in the CLI
Path to CSV file: /app/data/my-tasks.csv
```

---

## Database

SQLite file: `data/household.db`

### Schema overview

| Table | Purpose |
|---|---|
| `households` | The [families](#several-families-on-one-server): name, the code of their login link, and time zone (not used yet) |
| `users` | App users with bcrypt-hashed passwords, avatar colors, role, active flag, and how much of the [news](#recorrido-guiado-y-novedades) they've seen |
| `tasks` | Task definitions (name, frequency type, frequency config as JSON) |
| `task_logs` | Immutable completion records (task, user, timestamp) |
| `task_checks` | The [daily photo checks](#daily-photo-checks): day, kind (`photo` / `inspection`), task, photo, and the manager's rating and comment |
| `check_draws` | The days whose checks have been drawn, so deleting checks never triggers a new draw |
| `days_off` | The housekeeper's days off (no checks drawn) |
| `work_shifts` | The housekeeper's [entries and exits](#entradas-y-salidas-working-hours), and who corrected them |
| `push_subscriptions` | The phones that turned [notifications](#notifications) on, one row per phone |
| `app_state` | Small values kept across restarts (the day of the last morning reminder) |
| `grocery_items` | Item catalog with purchase counts for autocomplete sorting |
| `active_shopping_list` | Current shopping list (pending and purchased entries), with an optional note per item |
| `treatments` | Each person's medical treatments and supplements (`kind`: `medical` or `supplement`), with their dose times, dates and whether they're private |
| `dose_logs` | The doses taken: day, dose time (empty for an extra dose) and when it was marked |
| `dose_reminders` | The dose reminders already sent, so each is sent once |
| `ailments` | What each person felt, from and until when, and how strong |
| `ailment_treatments` | Which treatments were prescribed or taken for each ailment |
| `vital_signs` | Each person's blood pressure, glucose, weight and temperature readings, with when they were measured and the caregiver who noted them |
| `agent_keys` | Each person's [agent keys](#agent-keys) (only their hash) |

Every table except `households` has a `household_id`: the home each row belongs to. `app/household_scope.py` filters by it. Names of people and products are unique within a home, not in the whole database.

Completed tasks are **never deleted** from `task_logs` — the full history is always queryable. Tasks themselves use soft-delete (`is_active = false`) to preserve the log trail.

Task photos are files in `data/photos/` (the database stores their paths), so back up the whole `data/` folder, not just `household.db`.

The tables are created, and kept up to date, by **migrations**: small numbered scripts in `app/migrations/versions/`, one per change to the tables. Every time the app starts it applies the ones the database doesn't have yet (the log shows a `Running upgrade …` line for each), so updating the app updates the database too and your data is kept. Databases from before migrations existed are brought up to date by the first one.

When you change a model in `app/models.py`, add a migration for it and read what it generated (autogenerate is a first draft):

```bash
uv run alembic -c app/migrations/alembic.ini revision --autogenerate -m "add a note to shopping items"
```

`tests/test_migrations.py` fails if `models.py` and the migrations disagree, so a forgotten migration is caught by the tests.

To reset the database (start fresh):

```powershell
# Windows
Remove-Item data\household.db
uv run python -m app.main  # tables are recreated automatically on startup
```

```bash
# Linux / macOS
rm data/household.db
uv run python -m app.main
```
