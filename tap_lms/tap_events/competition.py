import frappe

from tap_lms.onboarding.utils import _phone_filter, _respond


@frappe.whitelist(allow_guest=True)
def check_competition_enrollment(competition_name, school_id=None, student_phone=None, teacher_phone=None):
    if not school_id:
        if student_phone:
            school_id = _latest_school("Student", "phone", "Student Enrollment", student_phone)
        elif teacher_phone:
            school_id = _latest_school("Teacher", "phone_number", "Teacher Enrollment", teacher_phone)
        else:
            return _respond(400, {"status": "failure", "message": "Provide school_id, student_phone or teacher_phone"})
        if not school_id:
            return _respond(404, {"status": "failure", "message": "No enrolled school found for this phone"})

    school = frappe.db.get_value("School", school_id, ["name1", "city", "state"], as_dict=True)
    if not school:
        return _respond(404, {"status": "failure", "message": f"School {school_id} not found"})

    school_competition_name = frappe.db.get_value(
        "School Event Enrollment",
        {"parenttype": "School", "parent": school_id, "batch_event_name": competition_name},
        "school_competition_name",
    )
    if not school_competition_name:
        return _respond(200, {"enrolled": False, "message": "School not enrolled in competition"})
    _respond(200, {
        "enrolled": True,
        "school_name": school.name1,
        "school_city": school.city,
        "school_state": school.state,
        "school_competition_name": school_competition_name,
    })


def _latest_school(doctype, phone_field, enrollment_doctype, phone):
    person = frappe.db.get_value(doctype, _phone_filter(phone_field, phone), "name")
    if not person:
        return None
    return frappe.db.get_value(
        enrollment_doctype,
        {"parenttype": doctype, "parent": person},
        "school",
        order_by="idx desc",
    )


ENROLL_FLAG = {"Student": "enroll_students", "Teacher": "enroll_teachers"}


def on_school_update(doc, method):
    """Queue event enrollment for rows whose enroll_students / enroll_teachers was just ticked."""
    before = doc.get_doc_before_save()
    old_rows = {row.name: row for row in before.event_enrollments} if before else {}
    for row in doc.event_enrollments:
        old = old_rows.get(row.name)
        for doctype, flag in ENROLL_FLAG.items():
            if row.get(flag) and not (old and old.get(flag)):
                frappe.enqueue(
                    "tap_lms.tap_events.competition.enroll_school_in_event",
                    doctype=doctype,
                    school=doc.name,
                    batch_event=row.batch_event_name,
                    date_of_joining=row.date_of_joining,
                    enqueue_after_commit=True,
                )


def enroll_school_in_event(doctype, school, batch_event, date_of_joining):
    """Add the event to every Student/Teacher whose latest enrollment is at this school."""
    extra = ", vertical, grade" if doctype == "Student" else ""
    people = frappe.db.sql(f"""
        SELECT * FROM (
            SELECT DISTINCT ON (parent) parent, school{extra}
            FROM "tab{doctype} Enrollment"
            WHERE parenttype = %s
            ORDER BY parent, idx DESC
        ) latest
        WHERE school = %s
    """, (doctype, school), as_dict=True)
    for person in people:
        _add_event_row(doctype, person.parent, batch_event, date_of_joining, person)


def on_person_update(doc, method):
    """Student/Teacher hook: a new enrollment row enrolls them in the school's active events."""
    before = doc.get_doc_before_save()
    old_names = {row.name for row in before.enrollment} if before else set()
    if any(row.name not in old_names for row in doc.enrollment):
        enroll_in_active_events(doc.doctype, doc.name)


def enroll_in_active_events(doctype, person):
    """Add the person to every active event of the school on their latest enrollment."""
    fields = ["school", "vertical", "grade"] if doctype == "Student" else ["school"]
    latest = frappe.db.get_value(
        f"{doctype} Enrollment",
        {"parenttype": doctype, "parent": person},
        fields,
        order_by="idx desc",
        as_dict=True,
    )
    if not latest or not latest.school:
        return

    events = frappe.db.sql(f"""
        SELECT see.batch_event_name, see.date_of_joining
        FROM "tabSchool Event Enrollment" see
        JOIN "tabBatch" b ON b.name = see.batch_event_name
        WHERE see.parenttype = 'School'
          AND see.parent = %s
          AND see.{ENROLL_FLAG[doctype]} = 1
          AND CURRENT_DATE BETWEEN b.start_date AND b.end_date
    """, latest.school, as_dict=True)
    for event in events:
        _add_event_row(doctype, person, event.batch_event_name, event.date_of_joining, latest)


def _add_event_row(doctype, person, event, date_of_joining, enrollment):
    child = f"{doctype} Event Enrollment"
    existing = frappe.get_all(child, {"parenttype": doctype, "parent": person}, pluck="event")
    if event in existing:
        return
    row = {
        "doctype": child,
        "parent": person,
        "parenttype": doctype,
        "parentfield": "event_enrollments",
        "idx": len(existing) + 1,
        "event": event,
        "date_of_joining": date_of_joining,
        "school": enrollment.school,
    }
    if doctype == "Student":
        row.update(vertical=enrollment.vertical, grade=enrollment.grade)
    frappe.get_doc(row).db_insert()
