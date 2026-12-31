from datetime import datetime, timedelta

from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestBookController(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="snippet_api", groups="base.group_user")
        company_b = cls.env["res.company"].create({"name": "Société B"})
        cls.env["snippet.book"].create([
            {"name": "API stock faible", "price": 5000, "quantity": 3, "isbn": "9782020415195"},
            {"name": "API en stock", "quantity": 50},
            {"name": "API société B", "quantity": 3, "company_id": company_b.id},
        ])

    def _key(self, user):
        expiration = datetime.now() + timedelta(hours=1)
        return self.env["res.users.apikeys"].with_user(user)._generate("rpc", "test", expiration)

    def _get(self, params="", key=None):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.url_open(f"/snippets/books{params}", headers=headers)

    def _names(self, response):
        self.assertEqual(response.status_code, 200)
        return [book["name"] for book in response.json() if book["name"].startswith("API")]

    def test_list_books(self):
        key = self._key(self.user)
        # Règle multi-société : le livre de la société B n'est pas renvoyé.
        self.assertEqual(self._names(self._get("?limit=100", key)), ["API en stock", "API stock faible"])
        response = self._get("?status=low&limit=100", key)
        self.assertEqual(self._names(response), ["API stock faible"])
        book = next(b for b in response.json() if b["name"] == "API stock faible")
        self.assertRegex(book.pop("reference"), r"^LIV/")
        self.assertEqual(book, {
            "name": "API stock faible", "isbn": "9782020415195", "price": 5000, "quantity": 3, "status": "low",
        })
        self.assertEqual(len(self._get("?limit=1", key).json()), 1)

    def test_limit_is_capped(self):
        self.env["snippet.book"].create([{"name": f"Livre {i}"} for i in range(101)])
        self.assertEqual(len(self._get("?limit=5000", self._key(self.user)).json()), 100)

    def test_bad_parameters(self):
        key = self._key(self.user)
        self.assertEqual(self._get("?status=unknown", key).status_code, 400)
        self.assertEqual(self._get("?limit=abc", key).status_code, 400)

    def test_authentication(self):
        with mute_logger("odoo.http"):
            self.assertEqual(self._get().status_code, 401)
            self.assertEqual(self._get(key="not-a-valid-key").status_code, 401)
            # Clé valable, mais utilisateur du portail sans droit sur les livres.
            portal = new_test_user(self.env, login="snippet_portal", groups="base.group_portal")
            self.assertEqual(self._get(key=self._key(portal)).status_code, 403)
