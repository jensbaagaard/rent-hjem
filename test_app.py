import http.client
import json
import sqlite3
import tempfile
import threading
import unittest

from app import Server

PNG = b"\x89PNG\r\n\x1a\n" + b"drawing"
ICON = "data:image/png;base64,iVBORw0KGgo="


class Client(unittest.TestCase):
    def call(self, method, path, body=None):
        connection = http.client.HTTPConnection(*self.server.server_address)
        payload = body if isinstance(body, bytes) or body is None else json.dumps(body)
        connection.request(method, path, payload, {"Cookie": self.cookie})
        response = connection.getresponse()
        self.cookie = (response.getheader("Set-Cookie") or self.cookie).split(";")[0]
        content = response.read()
        connection.close()
        is_json = response.getheader("Content-Type") == "application/json"
        return response.status, json.loads(content) if is_json else content


class AppTest(Client):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.server = Server(("127.0.0.1", 0), f"{self.directory.name}/app.db", "hemmeligt", ["Jens", "Anna"])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = ""
        self.call("POST", "/api/login", {"password": "hemmeligt"})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.directory.cleanup()

    def test_recurring_task_is_due_again_counted_from_the_day_it_was_completed(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Jens"], "due": "2026-12-01", "every_days": 7}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2026-12-17")

    def test_one_off_task_disappears_when_completed(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Pudse vinduer", "assignees": [], "due": "2026-12-10", "every_days": None}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"], [])

    def test_task_without_a_schedule_stays_on_the_list_and_remembers_who_did_it_last(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Tømme opvaskeren", "assignees": [], "due": None, "every_days": None}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(
            (state["tasks"][0]["due"], state["tasks"][0]["last_done"], state["tasks"][0]["last_by"]),
            (None, "2026-12-10", "Anna"),
        )

    def test_task_without_a_date_cannot_repeat_on_a_schedule(self):
        status, _ = self.call(
            "POST", "/api/tasks", {"title": "Vaske tøj", "assignees": [], "due": None, "every_days": 7}
        )

        self.assertEqual(status, 400)

    def test_task_keeps_who_is_responsible_and_its_icon(self):
        _, task = self.call(
            "POST",
            "/api/tasks",
            {"title": "Skifte sengetøj", "assignees": ["Jens", "Anna"], "due": "2026-12-10", "every_days": 14, "icon": ICON},
        )

        _, state = self.call("GET", "/api/state")

        self.assertEqual(
            state["tasks"],
            [
                {
                    "id": task["id"],
                    "title": "Skifte sengetøj",
                    "assignees": ["Jens", "Anna"],
                    "due": "2026-12-10",
                    "every_days": 14,
                    "icon": ICON,
                    "last_done": None,
                    "last_by": None,
                    "description": "",
                    "turn": None,
                    "no_pause": False,
                    "paused_from": None,
                }
            ],
        )

    def test_task_keeps_its_description(self):
        self.call(
            "POST",
            "/api/tasks",
            {"title": "Vande planterne", "assignees": [], "due": None, "every_days": None, "description": "Ikke kaktussen"},
        )

        _, state = self.call("GET", "/api/state")

        self.assertEqual(state["tasks"][0]["description"], "Ikke kaktussen")

    def test_description_can_be_changed_later(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Vande planterne", "assignees": [], "due": None, "every_days": None}
        )

        self.call(
            "PUT",
            f"/api/tasks/{task['id']}",
            {"title": "Vande planterne", "assignees": [], "due": None, "every_days": None, "description": "Også altanen"},
        )

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["description"], "Også altanen")

    def test_description_that_is_too_long_is_rejected(self):
        status, _ = self.call(
            "POST",
            "/api/tasks",
            {"title": "Vande planterne", "assignees": [], "due": None, "every_days": None, "description": "x" * 2001},
        )

        self.assertEqual(status, 400)

    def test_tasks_saved_before_descriptions_existed_are_kept(self):
        self.server.shutdown()
        self.server.server_close()
        path = f"{self.directory.name}/old.db"
        old = sqlite3.connect(path)
        old.execute(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, assignees TEXT NOT NULL,"
            " due TEXT, every_days INTEGER, icon TEXT, last_done TEXT, last_by TEXT)"
        )
        old.execute("INSERT INTO tasks (title, assignees) VALUES ('Vaske tøj', '[]')")
        old.commit()
        old.close()

        self.server = Server(("127.0.0.1", 0), path, "hemmeligt", ["Jens", "Anna"])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.call("POST", "/api/login", {"password": "hemmeligt"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual((state["tasks"][0]["title"], state["tasks"][0]["description"]), ("Vaske tøj", ""))

    def test_app_knows_that_no_one_is_home_until_the_day_they_return(self):
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["away"], {"from": "2099-01-01", "until": "2099-01-08"})

    def test_task_waits_while_no_one_is_home_and_is_due_that_many_days_later(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7})
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        _, away = self.call("GET", "/api/state")
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})
        _, home = self.call("GET", "/api/state")

        self.assertEqual((away["tasks"][0]["due"], away["tasks"][0]["paused_from"]), ("2099-01-03", "2099-01-01"))
        self.assertEqual((home["tasks"][0]["due"], home["tasks"][0]["paused_from"]), ("2099-01-10", None))
        self.assertIsNone(home["away"])

    def test_coming_home_early_only_delays_tasks_by_the_days_actually_away(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7})
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("POST", "/api/away/end", {"today": "2099-01-04"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-06")

    def test_tasks_continue_on_their_own_when_the_day_of_return_has_come(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2020-01-03", "every_days": 7})
        self.call("POST", "/api/away", {"today": "2020-01-01", "until": "2020-01-08"})

        _, state = self.call("GET", "/api/state")

        self.assertIsNone(state["away"])
        self.assertEqual((state["tasks"][0]["due"], state["tasks"][0]["paused_from"]), ("2020-01-10", None))

    def test_task_that_keeps_counting_is_not_delayed_by_being_away(self):
        self.call(
            "POST", "/api/tasks",
            {"title": "Vande planter", "assignees": [], "due": "2099-01-03", "every_days": 7, "no_pause": True},
        )
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        _, away = self.call("GET", "/api/state")
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})
        _, home = self.call("GET", "/api/state")

        self.assertEqual((away["tasks"][0]["no_pause"], away["tasks"][0]["paused_from"]), (True, None))
        self.assertEqual(home["tasks"][0]["due"], "2099-01-03")

    def test_task_set_to_keep_counting_while_away_stops_waiting(self):
        task = {"title": "Vande planter", "assignees": [], "due": "2099-01-03", "every_days": 7}
        _, created = self.call("POST", "/api/tasks", task)
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("PUT", f"/api/tasks/{created['id']}", {**task, "no_pause": True})
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-03")

    def test_task_renamed_while_away_still_waits(self):
        task = {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7}
        _, created = self.call("POST", "/api/tasks", task)
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("PUT", f"/api/tasks/{created['id']}", {**task, "title": "Støvsuge stuen"})
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual((state["tasks"][0]["title"], state["tasks"][0]["due"]), ("Støvsuge stuen", "2099-01-10"))

    def test_task_given_a_new_date_while_away_keeps_that_date(self):
        task = {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7}
        _, created = self.call("POST", "/api/tasks", task)
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("PUT", f"/api/tasks/{created['id']}", {**task, "due": "2099-01-09"})
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-09")

    def test_task_added_while_away_keeps_its_date(self):
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})
        self.call("POST", "/api/tasks", {"title": "Pakke ud", "assignees": [], "due": "2099-01-08"})

        self.call("POST", "/api/away/end", {"today": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-08")

    def test_task_completed_while_away_is_due_again_counted_from_that_day(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7}
        )
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2099-01-02"})
        self.call("POST", "/api/away/end", {"today": "2099-01-08"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-09")

    def test_changing_the_day_of_return_keeps_tasks_waiting_for_the_whole_time_away(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7})
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        self.call("POST", "/api/away", {"today": "2099-01-05", "until": "2099-01-15"})
        self.call("POST", "/api/away/end", {"today": "2099-01-15"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["due"], "2099-01-17")

    def test_day_of_return_that_is_not_after_today_is_rejected(self):
        status, _ = self.call("POST", "/api/away", {"today": "2099-01-08", "until": "2099-01-08"})

        self.assertEqual(status, 400)

    def test_calendar_shows_waiting_tasks_after_the_day_of_return(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": "2099-01-03", "every_days": 7})
        self.call("POST", "/api/away", {"today": "2099-01-01", "until": "2099-01-08"})

        [event] = self.calendar_events("alle.ics")

        self.assertEqual(event["DTSTART;VALUE=DATE"], "20990110")

    def test_completed_task_is_added_to_the_history(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Anna"], "due": "2026-12-01", "every_days": 7}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        [entry] = state["history"]
        self.assertEqual((entry["title"], entry["who"], entry["day"]), ("Støvsuge", "Jens", "2026-12-10"))

    def test_one_off_task_stays_in_the_history_with_its_drawing_after_it_is_gone(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Pudse vinduer", "assignees": [], "due": "2026-12-10", "icon": ICON}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"], [])
        self.assertEqual((state["history"][0]["title"], state["history"][0]["icon"]), ("Pudse vinduer", ICON))

    def test_deleted_task_stays_in_the_history_with_its_drawing(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Vande planterne", "assignees": [], "due": None, "icon": ICON}
        )
        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        self.call("DELETE", f"/api/tasks/{task['id']}")

        _, state = self.call("GET", "/api/state")
        self.assertEqual(
            (state["history"][0]["title"], state["history"][0]["icon"], state["history"][0]["task_id"]),
            ("Vande planterne", ICON, None),
        )

    def test_history_lists_the_newest_first(self):
        _, first = self.call("POST", "/api/tasks", {"title": "Vaske tøj", "assignees": [], "due": None})
        _, second = self.call("POST", "/api/tasks", {"title": "Tømme opvaskeren", "assignees": [], "due": None})

        self.call("POST", f"/api/tasks/{first['id']}/complete", {"who": "Jens", "today": "2026-12-09"})
        self.call("POST", f"/api/tasks/{second['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual([entry["title"] for entry in state["history"]], ["Tømme opvaskeren", "Vaske tøj"])

    def test_everything_that_has_been_done_is_counted(self):
        _, task = self.call("POST", "/api/tasks", {"title": "Vaske tøj", "assignees": [], "due": None})

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-09"})
        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["done_count"], 2)

    def test_tasks_done_before_the_history_existed_start_it_with_their_last_completion(self):
        self.server.shutdown()
        self.server.server_close()
        path = f"{self.directory.name}/old.db"
        old = sqlite3.connect(path)
        old.execute(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, assignees TEXT NOT NULL,"
            " due TEXT, every_days INTEGER, icon TEXT, last_done TEXT, last_by TEXT)"
        )
        old.execute(
            "INSERT INTO tasks (title, assignees, last_done, last_by) VALUES ('Vaske tøj', '[]', '2026-12-01', 'Anna')"
        )
        old.commit()
        old.close()

        self.server = Server(("127.0.0.1", 0), path, "hemmeligt", ["Jens", "Anna"])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.call("POST", "/api/login", {"password": "hemmeligt"})

        _, state = self.call("GET", "/api/state")
        [entry] = state["history"]
        self.assertEqual((entry["title"], entry["who"], entry["day"]), ("Vaske tøj", "Anna", "2026-12-01"))

    def test_shared_task_passes_to_the_partner_when_completed(self):
        _, task = self.call(
            "POST", "/api/tasks",
            {"title": "Skifte sengetøj", "assignees": [], "due": "2026-12-10", "every_days": 14, "turn": "Jens"},
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})
        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["turn"], "Anna")
        self.assertEqual(state["tasks"][0]["assignees"], ["Jens", "Anna"])

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-24"})
        _, state = self.call("GET", "/api/state")
        self.assertEqual((state["tasks"][0]["turn"], state["tasks"][0]["due"]), ("Jens", "2027-01-07"))

    def test_shared_task_done_out_of_turn_goes_to_the_other_person_next(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": None, "every_days": None, "turn": "Jens"}
        )

        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["turn"], "Jens")

    def test_task_can_stop_being_shared(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": None, "every_days": None, "turn": "Anna"}
        )

        self.call("PUT", f"/api/tasks/{task['id']}", {"title": "Støvsuge", "assignees": ["Anna"], "due": None, "turn": None})
        self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Anna", "today": "2026-12-10"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual((state["tasks"][0]["turn"], state["tasks"][0]["assignees"]), (None, ["Anna"]))

    def test_turn_for_an_unknown_person_is_rejected(self):
        status, _ = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": [], "due": None, "turn": "Ukendt"}
        )

        self.assertEqual(status, 400)

    def calendar_events(self, feed):
        _, state = self.call("GET", "/api/state")
        connection = http.client.HTTPConnection(*self.server.server_address)
        connection.request("GET", f"/calendar/{state['calendar']}/{feed}")
        response = connection.getresponse()
        body = response.read().decode()
        connection.close()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/calendar; charset=utf-8")
        unfolded = body.replace("\r\n ", "")
        return [
            dict(line.split(":", 1) for line in event.strip().split("\r\n") if ":" in line)
            for event in unfolded.split("BEGIN:VEVENT")[1:]
        ]

    def test_calendar_shows_tasks_with_a_date_on_their_day(self):
        self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Jens"], "due": "2099-01-05", "every_days": 7})
        self.call("POST", "/api/tasks", {"title": "Tømme opvaskeren", "assignees": [], "due": None})

        events = self.calendar_events("alle.ics")

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["SUMMARY"], "Støvsuge")
        self.assertEqual(events[0]["DTSTART;VALUE=DATE"], "20990105")
        self.assertEqual(events[0]["DTEND;VALUE=DATE"], "20990106")

    def test_personal_calendar_only_has_that_persons_tasks_and_turns(self):
        self.call("POST", "/api/tasks", {"title": "Jens alene", "assignees": ["Jens"], "due": "2099-01-01"})
        self.call("POST", "/api/tasks", {"title": "Anna alene", "assignees": ["Anna"], "due": "2099-01-01"})
        self.call("POST", "/api/tasks", {"title": "Sammen", "assignees": ["Jens", "Anna"], "due": "2099-01-01"})
        self.call("POST", "/api/tasks", {"title": "Annas tur", "assignees": [], "due": "2099-01-01", "turn": "Anna"})

        jens = [event["SUMMARY"] for event in self.calendar_events("1.ics")]
        anna = [event["SUMMARY"] for event in self.calendar_events("2.ics")]

        self.assertEqual(jens, ["Jens alene", "Sammen"])
        self.assertEqual(anna, ["Anna alene", "Sammen", "Annas tur"])

    def test_overdue_task_is_shown_today_in_the_calendar(self):
        self.call("POST", "/api/tasks", {"title": "Pudse vinduer", "assignees": [], "due": "2000-01-01"})

        [event] = self.calendar_events("alle.ics")

        self.assertEqual(event["SUMMARY"], "Forsinket: Pudse vinduer")
        self.assertNotEqual(event["DTSTART;VALUE=DATE"], "20000101")

    def test_calendar_text_is_escaped(self):
        self.call(
            "POST", "/api/tasks",
            {"title": "Vaske, tørre; folde", "assignees": [], "due": "2099-01-01", "description": "Linje 1\nLinje 2"},
        )

        [event] = self.calendar_events("alle.ics")

        self.assertEqual(event["SUMMARY"], "Vaske\\, tørre\\; folde")
        self.assertTrue(event["DESCRIPTION"].endswith("Linje 1\\nLinje 2"))

    def test_calendar_with_a_wrong_or_old_link_is_not_found(self):
        _, state = self.call("GET", "/api/state")
        self.call("POST", "/api/calendar/reset")
        self.cookie = ""

        old, _ = self.call("GET", f"/calendar/{state['calendar']}/alle.ics")
        wrong, _ = self.call("GET", "/calendar/forkert/alle.ics")

        self.assertEqual((old, wrong), (404, 404))

    def test_calendar_link_is_only_given_out_after_login(self):
        self.cookie = ""

        status, _ = self.call("GET", "/api/state")

        self.assertEqual(status, 401)

    def test_task_handed_over_to_the_partner_belongs_to_the_partner(self):
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Vaske tøj", "assignees": ["Jens"], "due": "2026-12-10", "every_days": None}
        )

        self.call(
            "PUT",
            f"/api/tasks/{task['id']}",
            {"title": "Vaske tøj", "assignees": ["Anna"], "due": "2026-12-10", "every_days": None},
        )

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["tasks"][0]["assignees"], ["Anna"])

    def test_task_assigned_to_an_unknown_person_is_rejected(self):
        status, _ = self.call(
            "POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Naboen"], "due": "2026-12-10", "every_days": None}
        )

        self.assertEqual(status, 400)

    def test_task_icon_that_is_not_a_png_is_rejected(self):
        status, _ = self.call(
            "POST",
            "/api/tasks",
            {
                "title": "Støvsuge",
                "assignees": [],
                "due": "2026-12-10",
                "every_days": None,
                "icon": "data:text/html,<script>alert(1)</script>",
            },
        )

        self.assertEqual(status, 400)

    def test_face_drawn_by_a_person_is_shown_to_the_household(self):
        self.call("PUT", "/api/faces", {"who": "Anna", "icon": ICON})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["faces"], {"Anna": ICON})

    def test_face_can_be_removed_again(self):
        self.call("PUT", "/api/faces", {"who": "Anna", "icon": ICON})

        self.call("PUT", "/api/faces", {"who": "Anna", "icon": None})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["faces"], {})

    def test_completing_a_task_shows_a_drawing_made_by_the_partner(self):
        self.call("POST", "/api/drawings?author=Jens", PNG)
        _, annas_drawing = self.call("POST", "/api/drawings?author=Anna", PNG)
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Tømme skrald", "assignees": ["Jens"], "due": "2026-12-10", "every_days": None}
        )

        _, result = self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})

        self.assertEqual(result["drawing"], {"id": annas_drawing["id"], "author": "Anna"})

    def test_every_drawing_is_shown_before_any_is_repeated(self):
        _, first = self.call("POST", "/api/drawings?author=Anna", PNG)
        _, second = self.call("POST", "/api/drawings?author=Anna", PNG)
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Vande blomster", "assignees": ["Jens"], "due": "2026-12-10", "every_days": 1}
        )

        _, once = self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})
        _, twice = self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-11"})

        self.assertEqual({once["drawing"]["id"], twice["drawing"]["id"]}, {first["id"], second["id"]})

    def test_no_drawing_is_shown_when_the_partner_has_not_made_one(self):
        self.call("POST", "/api/drawings?author=Jens", PNG)
        _, task = self.call(
            "POST", "/api/tasks", {"title": "Støve af", "assignees": ["Jens"], "due": "2026-12-10", "every_days": None}
        )

        _, result = self.call("POST", f"/api/tasks/{task['id']}/complete", {"who": "Jens", "today": "2026-12-10"})

        self.assertIsNone(result["drawing"])

    def test_saved_drawing_is_served_back_as_the_same_image(self):
        _, drawing = self.call("POST", "/api/drawings?author=Anna", PNG)

        status, image = self.call("GET", f"/api/drawings/{drawing['id']}")

        self.assertEqual((status, image), (200, PNG))

    def test_new_drawing_does_not_take_over_the_address_of_a_deleted_one(self):
        _, deleted = self.call("POST", "/api/drawings?author=Anna", PNG)
        self.call("DELETE", f"/api/drawings/{deleted['id']}")

        _, new = self.call("POST", "/api/drawings?author=Anna", PNG)

        self.assertNotEqual(new["id"], deleted["id"])

    def test_upload_that_is_not_an_image_is_rejected(self):
        status, _ = self.call("POST", "/api/drawings?author=Anna", b"<script>alert(1)</script>")

        self.assertEqual(status, 400)

    def test_login_page_and_its_font_are_served_without_login(self):
        self.cookie = ""

        page_status, _ = self.call("GET", "/")
        font_status, font = self.call("GET", "/font.woff2")
        cute_status, cute = self.call("GET", "/cute.woff2")

        self.assertEqual(
            (page_status, font_status, font[:4], cute_status, cute[:4]), (200, 200, b"wOF2", 200, b"wOF2")
        )

    def test_requests_without_login_are_rejected(self):
        self.cookie = ""

        status, _ = self.call("GET", "/api/state")

        self.assertEqual(status, 401)

    def test_wrong_password_does_not_log_in(self):
        self.cookie = ""

        login_status, _ = self.call("POST", "/api/login", {"password": "forkert"})
        state_status, _ = self.call("GET", "/api/state")

        self.assertEqual((login_status, state_status), (403, 401))


class SetupTest(Client):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = f"{self.directory.name}/app.db"
        self.start()

    def tearDown(self):
        self.stop()
        self.directory.cleanup()

    def start(self, people=None):
        self.server = Server(("127.0.0.1", 0), self.path, "hemmeligt", people)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = ""
        self.call("POST", "/api/login", {"password": "hemmeligt"})

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def test_a_new_home_has_nobody_in_it_until_the_names_are_given(self):
        _, state = self.call("GET", "/api/state")

        self.assertEqual(state["people"], [])

    def test_the_two_names_each_get_their_half_of_the_heart(self):
        _, saved = self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Sofie"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(saved["people"], ["Mikkel<2", "Sofie3<"])
        self.assertEqual(state["people"], ["Mikkel<2", "Sofie3<"])

    def test_the_names_are_still_there_after_a_restart(self):
        self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Sofie"})
        self.stop()

        self.start()

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["people"], ["Mikkel<2", "Sofie3<"])

    def test_a_heart_that_is_typed_along_is_not_doubled(self):
        _, saved = self.call("POST", "/api/setup", {"first": "Mikkel<2", "second": "Sofie 3<"})

        self.assertEqual(saved["people"], ["Mikkel<2", "Sofie3<"])

    def test_the_names_cannot_be_changed_once_they_are_given(self):
        self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Sofie"})

        status, _ = self.call("POST", "/api/setup", {"first": "Naboen", "second": "Nabokonen"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(status, 400)
        self.assertEqual(state["people"], ["Mikkel<2", "Sofie3<"])

    def test_two_people_with_the_same_name_are_rejected(self):
        status, _ = self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Mikkel"})

        self.assertEqual(status, 400)

    def test_a_missing_or_far_too_long_name_is_rejected(self):
        empty, _ = self.call("POST", "/api/setup", {"first": "   ", "second": "Sofie"})
        heart_only, _ = self.call("POST", "/api/setup", {"first": "<2", "second": "Sofie"})
        long, _ = self.call("POST", "/api/setup", {"first": "M" * 21, "second": "Sofie"})
        missing, _ = self.call("POST", "/api/setup", {"first": "Mikkel"})

        self.assertEqual((empty, heart_only, long, missing), (400, 400, 400, 400))

    def test_tasks_belong_to_the_names_the_home_was_given(self):
        self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Sofie"})

        status, _ = self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Mikkel<2"], "due": None})
        stranger, _ = self.call("POST", "/api/tasks", {"title": "Støvsuge", "assignees": ["Mikkel"], "due": None})

        self.assertEqual((status, stranger), (200, 400))

    def test_a_home_from_before_the_names_were_asked_for_keeps_the_ones_it_had(self):
        self.stop()
        self.start(["Jens<2", "Lilla3<"])
        self.call("POST", "/api/tasks", {"title": "Vaske tøj", "assignees": ["Jens<2"], "due": None})
        self.stop()

        self.start()

        _, state = self.call("GET", "/api/state")
        self.assertEqual(state["people"], ["Jens<2", "Lilla3<"])

    def test_names_from_the_settings_leave_nothing_to_ask_about(self):
        self.stop()
        self.start(["Jens", "Anna"])

        status, _ = self.call("POST", "/api/setup", {"first": "Mikkel", "second": "Sofie"})

        _, state = self.call("GET", "/api/state")
        self.assertEqual(status, 400)
        self.assertEqual(state["people"], ["Jens", "Anna"])


if __name__ == "__main__":
    unittest.main()
