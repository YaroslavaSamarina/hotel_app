"""Веб-приложение «Гостиница»: просмотр, добавление, изменение и удаление
записей во всех 11 таблицах базы hotel.

Все экраны общие: описание таблиц лежит в словаре TABLES ниже.
Чтобы добавить столбец в форму, достаточно добавить его в описание таблицы.
"""
import os
from datetime import date, datetime
from decimal import Decimal

import psycopg2
import psycopg2.extras
from flask import Flask, abort, flash, g, redirect, render_template, request, url_for

# Строка подключения к базе (можно переопределить переменной окружения)
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgres://postgres:postgres@localhost:5432/hotel"
)

app = Flask(__name__)
app.secret_key = "hotel-study-project"


# ---------------------------------------------------------------------
# Описание таблиц
# kind: text, int, money, date, datetime, bool, select, fk
# null=True  — поле можно оставить пустым
# init       — значение, подставляемое в форму добавления ("now" = сейчас)
# ---------------------------------------------------------------------
def C(name, label, kind="text", **kw):
    return dict(name=name, label=label, kind=kind, **kw)


ROLES = ["администратор ИС", "администратор рецепции", "менеджер", "горничная", "бухгалтер"]
BENEFIT_STATUS = ["на проверке", "подтверждена", "отклонена"]
ROOM_STATUS = ["свободен", "занят", "ожидает уборки", "вне продажи"]
BOOKING_STATUS = ["новая", "подтверждена", "заселён", "выселен", "отменена"]
CLEAN_KIND = ["текущая", "выездная"]
CLEAN_STATUS = ["назначена", "выполнена", "принята"]

TABLE_LIST = [
    dict(name="positions", title="Должности", pk=["id"], identity=True, cols=[
        C("title", "Наименование"), C("department", "Подразделение")]),
    dict(name="employees", title="Сотрудники", pk=["id"], identity=True, cols=[
        C("full_name", "ФИО"), C("birth_date", "Дата рождения", "date"),
        C("phone", "Телефон (+7 XXX XXX-XX-XX)"), C("login", "Логин"),
        C("role", "Роль в системе", "select", choices=ROLES),
        C("hired_on", "Принят на работу", "date"),
        C("position_id", "Должность", "fk", fk="positions")]),
    dict(name="guests", title="Гости", pk=["id"], identity=True, cols=[
        C("full_name", "ФИО"), C("birth_date", "Дата рождения", "date"),
        C("doc_number", "Серия и номер документа"),
        C("phone", "Телефон (+7 XXX XXX-XX-XX)"),
        C("email", "Эл. почта", null=True),
        C("consent_on", "Дата согласия на ПДн", "date")]),
    dict(name="benefits", title="Льготы гостей", pk=["id"], identity=True, cols=[
        C("guest_id", "Гость", "fk", fk="guests"), C("kind", "Вид льготы"),
        C("document", "Подтверждающий документ"),
        C("discount_percent", "Скидка, %", "int"),
        C("valid_until", "Действует до", "date"),
        C("status", "Статус", "select", choices=BENEFIT_STATUS, init="на проверке")]),
    dict(name="room_categories", title="Категории номеров", pk=["id"], identity=True, cols=[
        C("title", "Наименование"), C("beds", "Количество мест", "int"),
        C("price_per_night", "Цена за сутки", "money"),
        C("prepay_percent", "Предоплата, %", "int")]),
    dict(name="rooms", title="Номера", pk=["id"], identity=True, cols=[
        C("number", "Номер комнаты"), C("floor", "Этаж", "int"),
        C("status", "Статус", "select", choices=ROOM_STATUS, init="свободен"),
        C("category_id", "Категория", "fk", fk="room_categories")]),
    dict(name="services", title="Услуги", pk=["id"], identity=True, cols=[
        C("code", "Код услуги"), C("title", "Наименование"),
        C("unit", "Единица измерения"), C("price", "Цена", "money"),
        C("is_active", "Доступна для заказа", "bool", init="true")]),
    dict(name="bookings", title="Бронирования", pk=["id"], identity=True, cols=[
        C("guest_id", "Гость-заказчик", "fk", fk="guests"),
        C("category_id", "Категория номера", "fk", fk="room_categories"),
        C("created_at", "Создана", "datetime", init="now"),
        C("arrive_on", "Дата заезда", "date"), C("depart_on", "Дата выезда", "date"),
        C("guests_count", "Количество гостей", "int"),
        C("price_per_night", "Цена за сутки", "money"),
        C("source", "Источник (сайт, рецепция...)"),
        C("status", "Статус", "select", choices=BOOKING_STATUS, init="новая")]),
    dict(name="stays", title="Проживания", pk=["id"], identity=True, cols=[
        C("booking_id", "Бронирование", "fk", fk="bookings"),
        C("room_id", "Номер", "fk", fk="rooms"),
        C("employee_id", "Оформил заселение", "fk", fk="employees"),
        C("check_in", "Фактический заезд", "datetime"),
        C("check_out", "Фактический выезд", "datetime", null=True)]),
    dict(name="provided_services", title="Оказанные услуги",
         pk=["stay_id", "service_id", "provided_at"], identity=False, cols=[
        C("stay_id", "Проживание", "fk", fk="stays"),
        C("service_id", "Услуга", "fk", fk="services"),
        C("provided_at", "Время оказания", "datetime", init="now"),
        C("quantity", "Количество", "int"), C("price", "Цена за единицу", "money"),
        C("paid_at", "Оплачено", "datetime", null=True),
        C("pay_method", "Способ оплаты", null=True),
        C("receipt_no", "Номер чека", null=True)]),
    dict(name="cleanings", title="Уборки номеров",
         pk=["room_id", "started_at"], identity=False, cols=[
        C("room_id", "Номер", "fk", fk="rooms"),
        C("started_at", "Начало", "datetime", init="now"),
        C("employee_id", "Горничная", "fk", fk="employees"),
        C("finished_at", "Окончание", "datetime", null=True),
        C("kind", "Вид уборки", "select", choices=CLEAN_KIND),
        C("status", "Статус", "select", choices=CLEAN_STATUS, init="назначена")]),
]
TABLES = {t["name"]: t for t in TABLE_LIST}

# Как показывать запись справочника в выпадающем списке и в таблице
FK_LABELS = {
    "positions": "SELECT id, title AS label FROM positions",
    "employees": "SELECT id, full_name AS label FROM employees",
    "guests": "SELECT id, full_name AS label FROM guests",
    "room_categories": "SELECT id, title AS label FROM room_categories",
    "rooms": "SELECT id, 'Номер ' || number AS label FROM rooms",
    "services": "SELECT id, title AS label FROM services",
    "bookings": ("SELECT b.id, 'Бронь №' || b.id || ' — ' || g.full_name || ' (заезд ' "
                 "|| to_char(b.arrive_on, 'DD.MM.YYYY') || ')' AS label "
                 "FROM bookings b JOIN guests g ON g.id = b.guest_id"),
    "stays": ("SELECT s.id, 'Проживание №' || s.id || ' — ' || g.full_name || ', номер ' "
              "|| r.number AS label FROM stays s "
              "JOIN bookings b ON b.id = s.booking_id "
              "JOIN guests g ON g.id = b.guest_id JOIN rooms r ON r.id = s.room_id"),
}

# Понятные сообщения для именованных ограничений базы
CONSTRAINT_MSG = {
    "phone_format": "Телефон должен быть в формате +7 XXX XXX-XX-XX.",
    "percent_range": "Процент должен быть от 0 до 100.",
    "money_not_negative": "Цена не может быть отрицательной.",
    "booking_dates": "Дата выезда должна быть позже даты заезда.",
    "stay_times": "Выезд должен быть позже заезда.",
    "cleaning_times": "Окончание уборки должно быть позже начала.",
    "adult_hire": "Сотрудника можно принять на работу только с 18 лет.",
    "guest_birth": "Дата рождения не может быть в будущем.",
    "known_role": "Такой роли нет в списке.",
    "known_room_status": "Такого статуса номера нет в списке.",
    "known_booking_status": "Такого статуса брони нет в списке.",
    "known_benefit_status": "Такого статуса льготы нет в списке.",
    "known_cleaning_kind": "Такого вида уборки нет в списке.",
    "known_cleaning_status": "Такого статуса уборки нет в списке.",
}


# ---------------------------------------------------------------------
# Подключение к базе
# ---------------------------------------------------------------------
def db():
    if "db" not in g:
        g.db = psycopg2.connect(DATABASE_URL)
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query(sql, params=()):
    with db().cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def execute(sql, params=()):
    """Выполняет запись. Если база отвергла запись — откатывает и возвращает текст ошибки."""
    try:
        with db().cursor() as cur:
            cur.execute(sql, params)
        db().commit()
        return None
    except psycopg2.Error as e:
        db().rollback()
        return explain(e)


def explain(e, table=None):
    """Переводит ошибку базы в понятное сообщение."""
    d = e.diag
    tech = d.message_primary or str(e)
    code = e.pgcode
    if code == "23505":
        msg = "Такая запись уже есть: значение должно быть уникальным."
    elif code == "23503":
        if tech.startswith("update or delete"):
            msg = "Нельзя удалить или изменить: на эту запись есть ссылки из других таблиц."
        else:
            msg = "Выбрана несуществующая связанная запись."
    elif code == "23502":
        label = d.column_name or ""
        for tbl in TABLE_LIST:
            for col in tbl["cols"]:
                if tbl["name"] == d.table_name and col["name"] == d.column_name:
                    label = col["label"]
        msg = "Не заполнено обязательное поле: %s." % label
    elif code == "23514":
        msg = CONSTRAINT_MSG.get(d.constraint_name, "Нарушено ограничение базы: %s." % d.constraint_name)
    elif code == "P0001":
        return tech  # сообщение триггера уже на русском
    elif code in ("22P02", "22007", "22008", "22003", "22001"):
        msg = "Значение введено в неверном формате или слишком длинное."
    else:
        msg = "База отвергла запись."
    return "%s (%s)" % (msg, tech)


# ---------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------
def get_table(name):
    if name not in TABLES:
        abort(404)
    return TABLES[name]


def fk_options(table_name):
    rows = query("SELECT * FROM (%s) x ORDER BY label" % FK_LABELS[table_name])
    return [(str(r["id"]), r["label"]) for r in rows]


@app.template_filter("fmt")
def fmt(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        return "{:,.2f}".format(value).replace(",", " ")
    return str(value)


def form_value(col, value):
    """Значение из базы -> строка для поля формы."""
    if value is None:
        return ""
    if col["kind"] == "datetime":
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if col["kind"] == "date":
        return value.isoformat()
    if col["kind"] == "bool":
        return "true" if value else "false"
    return str(value)


def read_form(t):
    """Берёт значения полей из формы. Пустая строка превращается в NULL."""
    values = {}
    for c in t["cols"]:
        v = request.form.get(c["name"], "").strip()
        if c["kind"] == "money":
            v = v.replace(",", ".")
        values[c["name"]] = v
    return values


def to_params(values):
    return [v if v != "" else None for v in values]


def pk_from(source, t, prefix=""):
    pk = {}
    for name in t["pk"]:
        v = source.get(prefix + name)
        if v is None:
            abort(400)
        pk[name] = v
    return pk


def render_form(t, mode, values, old_pk=None):
    fields = []
    for c in t["cols"]:
        f = dict(c)
        if c["kind"] == "fk":
            f["options"] = fk_options(c["fk"])
        elif c["kind"] == "select":
            f["options"] = [(x, x) for x in c["choices"]]
        elif c["kind"] == "bool":
            f["options"] = [("true", "Да"), ("false", "Нет")]
        fields.append(f)
    return render_template("form.html", t=t, mode=mode, fields=fields,
                           values=values, old_pk=old_pk or {}, tables=TABLE_LIST)


# ---------------------------------------------------------------------
# Страницы
# ---------------------------------------------------------------------
@app.route("/")
def index():
    items = []
    for t in TABLE_LIST:
        n = query('SELECT count(*) AS n FROM "%s"' % t["name"])[0]["n"]
        items.append((t, n))
    return render_template("index.html", items=items, tables=TABLE_LIST)


@app.route("/t/<name>/")
def list_rows(name):
    t = get_table(name)
    select, joins = ["t.*"], []
    for i, c in enumerate(t["cols"]):
        if c["kind"] == "fk":
            select.append('l%d.label AS "__l_%s"' % (i, c["name"]))
            joins.append('LEFT JOIN (%s) l%d ON l%d.id = t."%s"'
                         % (FK_LABELS[c["fk"]], i, i, c["name"]))
    order = ", ".join('t."%s"' % p for p in t["pk"])
    rows = query('SELECT %s FROM "%s" t %s ORDER BY %s'
                 % (", ".join(select), name, " ".join(joins), order))
    show = ([C("id", "№")] if t["identity"] else []) + t["cols"]
    view = []
    for r in rows:
        cells = []
        for c in show:
            cells.append(r["__l_" + c["name"]] if c["kind"] == "fk" else r[c["name"]])
        pk = {p: str(r[p]) for p in t["pk"]}
        view.append((cells, pk))
    return render_template("list.html", t=t, show=show, rows=view, tables=TABLE_LIST)


@app.route("/t/<name>/new", methods=["GET", "POST"])
def new_row(name):
    t = get_table(name)
    if request.method == "POST":
        values = read_form(t)
        names = ", ".join('"%s"' % c["name"] for c in t["cols"])
        marks = ", ".join(["%s"] * len(t["cols"]))
        err = execute('INSERT INTO "%s" (%s) VALUES (%s)' % (name, names, marks),
                      to_params(values.values()))
        if err is None:
            flash("Запись добавлена.", "ok")
            return redirect(url_for("list_rows", name=name))
        flash(err, "error")
        return render_form(t, "new", values)
    values = {}
    for c in t["cols"]:
        init = c.get("init", "")
        if init == "now":
            init = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        values[c["name"]] = init
    return render_form(t, "new", values)


@app.route("/t/<name>/edit", methods=["GET", "POST"])
def edit_row(name):
    t = get_table(name)
    where = " AND ".join('"%s" = %%s' % p for p in t["pk"])
    if request.method == "POST":
        old_pk = pk_from(request.form, t, "old_")
        values = read_form(t)
        sets = ", ".join('"%s" = %%s' % c["name"] for c in t["cols"])
        err = execute('UPDATE "%s" SET %s WHERE %s' % (name, sets, where),
                      to_params(values.values()) + [old_pk[p] for p in t["pk"]])
        if err is None:
            flash("Изменения сохранены.", "ok")
            return redirect(url_for("list_rows", name=name))
        flash(err, "error")
        return render_form(t, "edit", values, old_pk)
    pk = pk_from(request.args, t)
    rows = query('SELECT * FROM "%s" WHERE %s' % (name, where), [pk[p] for p in t["pk"]])
    if not rows:
        abort(404)
    values = {c["name"]: form_value(c, rows[0][c["name"]]) for c in t["cols"]}
    by_name = {c["name"]: c for c in t["cols"]}
    old_pk = {p: form_value(by_name.get(p, C(p, p)), rows[0][p]) for p in t["pk"]}
    return render_form(t, "edit", values, old_pk)


@app.route("/t/<name>/delete", methods=["POST"])
def delete_row(name):
    t = get_table(name)
    pk = pk_from(request.form, t)
    where = " AND ".join('"%s" = %%s' % p for p in t["pk"])
    err = execute('DELETE FROM "%s" WHERE %s' % (name, where), [pk[p] for p in t["pk"]])
    if err is None:
        flash("Запись удалена.", "ok")
    else:
        flash(err, "error")
    return redirect(url_for("list_rows", name=name))


if __name__ == "__main__":
    app.run(debug=True)
