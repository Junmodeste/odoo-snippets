import json

from lxml import etree
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestSnippets(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Book = cls.env["snippet.book"]
        cls.book = cls.Book.create({"name": "Les Soleils des indépendances", "price": 5000, "quantity": 3})

    def test_stored_compute(self):
        self.assertEqual(self.book.total_value, 15000)
        self.book.quantity = 4
        self.assertEqual(self.book.total_value, 20000)
        # Stocké : utilisable dans un domaine de recherche.
        self.assertIn(self.book, self.Book.search([("total_value", "=", 20000)]))

    def test_non_stored_compute(self):
        self.assertEqual(self.book.stock_status, "low")
        self.book.quantity = 0
        self.assertEqual(self.book.stock_status, "out")
        self.book.quantity = 50
        self.assertEqual(self.book.stock_status, "ok")

    def test_search_non_stored_compute(self):
        out = self.Book.create({"name": "Épuisé", "quantity": 0})
        full = self.Book.create({"name": "Stock plein", "quantity": 100})
        books = self.book | out | full
        domain = [("id", "in", books.ids)]
        self.assertEqual(self.Book.search(domain + [("stock_status", "=", "low")]), self.book)
        self.assertEqual(self.Book.search(domain + [("stock_status", "in", ["out", "ok"])]), out | full)
        self.assertEqual(self.Book.search(domain + [("stock_status", "!=", "out")]), self.book | full)

    def test_inverse_compute(self):
        self.assertAlmostEqual(self.book.price_incl_vat, 5900)
        # Écrire le champ calculé appelle la méthode inverse, qui met à jour price.
        self.book.price_incl_vat = 11800
        self.assertAlmostEqual(self.book.price, 10000)
        self.assertEqual(self.book.total_value, 30000)
        # Dans le formulaire, l'inverse ne s'exécute qu'à l'enregistrement :
        # price garde son ancienne valeur tant que le formulaire est ouvert.
        with Form(self.book) as form:
            form.price_incl_vat = 2360
            self.assertAlmostEqual(form.price, 10000)
        self.assertAlmostEqual(self.book.price, 2000)

    def test_display_name_and_name_search(self):
        self.assertEqual(self.book.display_name, "Les Soleils des indépendances")
        self.book.isbn = "9782020259766"
        self.assertEqual(self.book.display_name, "Les Soleils des indépendances (9782020259766)")
        # name_search interroge `_rec_names_search` : titre ou ISBN.
        self.assertIn(self.book.id, [r[0] for r in self.Book.name_search("0259766")])
        self.assertIn(self.book.id, [r[0] for r in self.Book.name_search("Soleils")])
        self.assertIn(self.book, self.Book.search([("display_name", "ilike", "9782020")]))

    def test_multi_company_rule(self):
        company_a = self.env.company
        company_b = self.env["res.company"].create({"name": "Société B"})
        self.assertEqual(self.book.company_id, company_a)
        book_b = self.Book.create({"name": "Livre B", "company_id": company_b.id})
        shared = self.Book.create({"name": "Livre partagé", "company_id": False})
        user = new_test_user(self.env, login="snippet_mc", company_id=company_a.id, company_ids=company_a.ids)
        domain = [("id", "in", (self.book | book_b | shared).ids)]
        # La règle masque le livre de la société B à un utilisateur de la société A.
        self.assertEqual(self.Book.with_user(user).search(domain), self.book | shared)
        with self.assertRaises(AccessError):
            book_b.with_user(user).read(["name"])
        # Avec accès aux deux sociétés actives, les trois livres sont visibles.
        user.company_ids = company_a | company_b
        both = self.Book.with_user(user).with_context(allowed_company_ids=[company_a.id, company_b.id])
        self.assertEqual(both.search(domain), self.book | book_b | shared)

    def test_sequence_reference(self):
        # ir.sequence : référence LIV/xxxxx unique, non recopiée par copy().
        self.assertRegex(self.book.reference, r"^LIV/\d{5}$")
        other = self.Book.create({"name": "Allah n'est pas obligé"})
        self.assertNotEqual(other.reference, self.book.reference)
        self.assertNotEqual(self.book.copy().reference, self.book.reference)
        # Référence fournie : gardée telle quelle.
        self.assertEqual(self.Book.create({"name": "Monnè", "reference": "OLD/1"}).reference, "OLD/1")
        # Un utilisateur interne (lecture seule sur ir.sequence) crée aussi des livres numérotés.
        user = new_test_user(self.env, login="snippet_seq", groups="base.group_user")
        self.assertRegex(self.Book.with_user(user).create({"name": "En attendant"}).reference, r"^LIV/\d{5}$")

    def test_read_group_stats(self):
        kourouma = self.env["res.partner"].create({"name": "Ahmadou Kourouma"})
        ba = self.env["res.partner"].create({"name": "Mariama Bâ"})
        self.book.author_id = kourouma  # 3 × 5000
        self.Book.create({"name": "Monnè", "author_id": kourouma.id, "price": 4000, "quantity": 2})
        self.Book.create({"name": "Une si longue lettre", "author_id": ba.id, "price": 3500, "quantity": 2})
        stats = self.Book.get_stock_by_author()
        authors = [s["author"] for s in stats]
        by_author = dict(zip(authors, stats))
        self.assertEqual(
            by_author["Ahmadou Kourouma"],
            {"author": "Ahmadou Kourouma", "books": 2, "quantity": 5, "value": 23000},
        )
        self.assertEqual(by_author["Mariama Bâ"]["value"], 7000)
        # Trié par valeur décroissante (order="total_value:sum desc").
        self.assertLess(authors.index("Ahmadou Kourouma"), authors.index("Mariama Bâ"))
        # having : seuls les auteurs d'au moins 2 livres.
        authors_2 = [s["author"] for s in self.Book.get_stock_by_author(min_books=2)]
        self.assertIn("Ahmadou Kourouma", authors_2)
        self.assertNotIn("Mariama Bâ", authors_2)
        # Les règles s'appliquent : un livre d'une autre société n'est pas compté.
        company_b = self.env["res.company"].create({"name": "Société B"})
        self.Book.create({"name": "Livre B", "author_id": ba.id, "quantity": 1, "company_id": company_b.id})
        user = new_test_user(self.env, login="snippet_stats", groups="base.group_user")
        user_stats = {s["author"]: s for s in self.Book.with_user(user).get_stock_by_author()}
        self.assertEqual(user_stats["Mariama Bâ"]["books"], 1)
        # Groupe vide (livre sans auteur) : libellé traduit.
        self.Book.create({"name": "Anonyme"})
        self.env["res.lang"]._activate_lang("fr_FR")
        self.env["ir.module.module"]._load_module_terms(["odoo_snippets_demo"], ["fr_FR"])
        authors_fr = [s["author"] for s in self.Book.with_context(lang="fr_FR").get_stock_by_author()]
        self.assertIn("Sans auteur", authors_fr)

    def test_pivot_graph_views(self):
        action = self.env.ref("odoo_snippets_demo.snippet_book_action")
        self.assertEqual(action.view_mode.split(","), ["list", "kanban", "form", "pivot", "graph"])
        views = self.Book.get_views([(False, "pivot"), (False, "graph")])["views"]
        self.assertIn('name="total_value"', views["pivot"]["arch"])
        self.assertIn('type="bar"', views["graph"]["arch"])
        # Ce que la vue pivot affiche : somme par auteur, calculée en base.
        author = self.env["res.partner"].create({"name": "Véronique Tadjo"})
        self.book.author_id = author
        groups = self.Book._read_group([("author_id", "=", author.id)], ["author_id"], ["total_value:sum"])
        self.assertEqual(groups, [(author, 15000)])

    def test_archive(self):
        author = self.env["res.partner"].create({"name": "Bernard Dadié"})
        self.book.write({"author_id": author.id, "isbn": "9782708701389"})
        other = self.Book.create({"name": "Climbié", "author_id": author.id, "quantity": 1})
        self.book.action_archive()
        self.assertFalse(self.book.active)
        # Archivé : invisible pour search, name_search et _read_group.
        self.assertNotIn(self.book, self.Book.search([("author_id", "=", author.id)]))
        self.assertFalse(self.Book.name_search("Soleils"))
        stats = {s["author"]: s for s in self.Book.get_stock_by_author()}
        self.assertEqual(stats["Bernard Dadié"]["books"], 1)
        # active_test=False : les livres archivés reviennent.
        all_books = self.Book.with_context(active_test=False).search([("author_id", "=", author.id)])
        self.assertEqual(all_books, self.book | other)
        # Le filtre « Archivé » de la vue de recherche.
        self.assertEqual(self.Book.search([("active", "=", False), ("author_id", "=", author.id)]), self.book)
        # La contrainte UNIQUE(isbn) compte aussi les livres archivés.
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Book.create({"name": "Doublon", "isbn": "9782708701389"})
        self.book.action_unarchive()
        self.assertIn(self.book, self.Book.search([("author_id", "=", author.id)]))

    def test_smart_button_action(self):
        author = self.env["res.partner"].create({"name": "Aminata Sow Fall"})
        self.book.author_id = author
        other = self.Book.create({"name": "La Grève des bàttu", "author_id": author.id})
        lonely = self.Book.create({"name": "Sans auteur"})
        self.assertEqual((self.book | other | lonely).mapped("author_book_count"), [2, 2, 0])
        # Le bouton renvoie une action : la liste des livres de l'auteur.
        action = self.book.action_view_author_books()
        self.assertEqual(action["res_model"], "snippet.book")
        self.assertEqual(self.Book.search(action["domain"]), self.book | other)
        # Un livre créé depuis cette liste reçoit l'auteur par défaut.
        created = self.Book.with_context(action["context"]).create({"name": "L'Appel des arènes"})
        self.assertEqual(created.author_id, author)
        # Le bouton est bien dans le formulaire (masqué sans auteur).
        arch = self.Book.get_views([(False, "form")])["views"]["form"]["arch"]
        self.assertIn('name="action_view_author_books"', arch)
        # Titre de l'action traduit.
        self.env["res.lang"]._activate_lang("fr_FR")
        self.env["ir.module.module"]._load_module_terms(["odoo_snippets_demo"], ["fr_FR"])
        action_fr = self.book.with_context(lang="fr_FR").action_view_author_books()
        self.assertEqual(action_fr["name"], "Livres de Aminata Sow Fall")

    def test_ondelete(self):
        empty = self.Book.create({"name": "Épuisé", "quantity": 0})
        # Un seul livre en stock bloque toute la suppression.
        with self.assertRaises(UserError) as error:
            (self.book | empty).unlink()
        self.assertIn("Les Soleils des indépendances", str(error.exception))
        self.assertTrue(empty.exists())
        empty.unlink()
        self.assertFalse(empty.exists())
        # at_uninstall=False : pas de contrôle pendant la désinstallation du module.
        self.patch(self.registry, "uninstalling_modules", {"odoo_snippets_demo"})
        self.book.unlink()
        self.assertFalse(self.book.exists())

    def test_server_action(self):
        other = self.Book.create({"name": "Monnè", "state": "to_order"})
        self.assertEqual(self.book.state, "available")
        action = self.env.ref("odoo_snippets_demo.snippet_book_action_discontinue")
        # L'action est proposée dans le menu « Action » de la liste et du formulaire.
        bindings = self.env["ir.actions.actions"].get_bindings("snippet.book")["action"]
        self.assertIn(action.id, [binding["id"] for binding in bindings])
        # Exécutée comme le fait le client web : modèle et lignes cochées dans le contexte.
        user = new_test_user(self.env, login="snippet_action", groups="base.group_user")
        books = self.book | other
        action.with_user(user).with_context(
            active_model="snippet.book", active_ids=books.ids, active_id=self.book.id,
        ).run()
        self.assertEqual(books.mapped("state"), ["discontinued", "discontinued"])

    def test_kanban_progressbar(self):
        author = self.env["res.partner"].create({"name": "Werewere Liking"})
        self.book.author_id = author
        self.Book.create([
            {"name": "Orphée-Dafric", "author_id": author.id, "state": "to_order"},
            {"name": "Elle sera de jaspe", "author_id": author.id, "state": "to_order"},
        ])
        arch = etree.fromstring(self.Book.get_views([(False, "kanban")])["views"]["kanban"]["arch"])
        bar = arch.find("progressbar")
        colors = json.loads(bar.get("colors"))
        # Une couleur par valeur du champ, sinon les livres restants ne sont pas comptés.
        self.assertEqual(set(colors), set(dict(self.Book._fields["state"].selection)))
        # Même appel que le client web pour remplir les barres.
        counts = self.Book.read_progress_bar(
            [("author_id", "=", author.id)], "author_id", {"field": bar.get("field"), "colors": colors},
        )
        self.assertEqual(list(counts.values()), [{"available": 1, "to_order": 2, "discontinued": 0}])

    def test_sql_view_report(self):
        author = self.env["res.partner"].create({"name": "Tanella Boni"})
        self.book.author_id = author  # 3 x 5000
        second = self.Book.create({"name": "Matins de couvre-feu", "author_id": author.id, "price": 1000, "quantity": 2})
        archived = self.Book.create({"name": "Archivé", "author_id": author.id, "quantity": 9, "active": False})
        company_b = self.env["res.company"].create({"name": "Société B"})
        self.Book.create({"name": "Livre B", "author_id": author.id, "quantity": 7, "company_id": company_b.id})
        # Deux fans du même livre : le stock ne doit pas être compté deux fois.
        self.env["res.partner"].create([
            {"name": "Fan 1", "favorite_book_id": self.book.id},
            {"name": "Fan 2", "favorite_book_id": self.book.id},
            {"name": "Fan 3", "favorite_book_id": second.id},
        ])
        user = new_test_user(self.env, login="snippet_report", groups="base.group_user")
        self.env.invalidate_all()
        Report = self.env["snippet.author.report"].with_user(user)
        # La règle multi-société masque la ligne de la société B.
        report = Report.search([("author_id", "=", author.id)])
        self.assertRecordValues(report, [{
            "company_id": self.env.company.id, "book_count": 2, "quantity": 5, "total_value": 17000, "fan_count": 3,
        }])
        self.assertIsInstance(report.fan_count, int)
        # _depends : un changement encore en attente est écrit avant la lecture.
        archived.active = True
        self.assertTrue(Report.search([("author_id", "=", author.id), ("quantity", "=", 14)]))
        # Lecture seule, même par les droits d'accès.
        with self.assertRaises(AccessError):
            report.write({"quantity": 0})

    def test_settings_threshold(self):
        full = self.Book.create({"name": "Stock plein", "quantity": 8})
        empty = self.Book.create({"name": "Épuisé", "quantity": 0})
        books = self.book | full | empty
        # Un simple utilisateur interne ne lit pas ir.config_parameter, mais voit le statut.
        user = new_test_user(self.env, login="snippet_settings", groups="base.group_user")

        def check(threshold, statuses):
            # Même chemin que la page Paramètres : formulaire, puis bouton Enregistrer.
            with Form(self.env["res.config.settings"]) as form:
                form.snippet_low_stock_threshold = threshold
            form.record.execute()
            self.env.invalidate_all()  # stock_status ne dépend pas du réglage
            as_user = books.with_user(user)
            self.assertEqual(as_user.mapped("stock_status"), statuses)
            # La recherche (search=) donne le même résultat que le calcul.
            for status in ("out", "low", "ok"):
                found = as_user.search([("id", "in", books.ids), ("stock_status", "=", status)])
                self.assertEqual(found, as_user.filtered(lambda b, s=status: b.stock_status == s))
            # La page Paramètres relit la valeur enregistrée.
            self.assertEqual(Form(self.env["res.config.settings"]).snippet_low_stock_threshold, threshold)

        with self.assertRaises(AccessError):
            self.env["ir.config_parameter"].with_user(user).search([]).read(["value"])
        self.assertEqual(Form(self.env["res.config.settings"]).snippet_low_stock_threshold, 5)
        self.assertEqual(books.with_user(user).mapped("stock_status"), ["low", "ok", "out"])
        check(10, ["low", "low", "out"])
        # L'action planifiée utilise le même seuil.
        self.Book._cron_flag_low_stock()
        self.assertTrue(full.needs_restock)
        check(2, ["ok", "ok", "out"])
        # 0 : plus de « stock faible », et un livre épuisé reste épuisé.
        check(0, ["ok", "ok", "out"])

    def test_onchange(self):
        with Form(self.Book) as form:
            form.name = "Allah n'est pas obligé"
            form.isbn = "978-2-02-041519-5"
            self.assertEqual(form.isbn, "9782020415195")

    def test_python_constraint(self):
        with self.assertRaises(ValidationError):
            self.book.price = -1

    def test_sql_constraints(self):
        self.book.isbn = "9782020415195"
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Book.create({"name": "Doublon", "isbn": "9782020415195"})
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Book.create({"name": "Stock négatif", "quantity": -1})

    def test_wizard(self):
        wizard = self.env["snippet.book.restock.wizard"].with_context(
            active_model="snippet.book", active_ids=self.book.ids,
        ).create({"quantity": 7})
        self.assertEqual(wizard.book_ids, self.book)
        wizard.action_restock()
        self.assertEqual(self.book.quantity, 10)

    def test_cron(self):
        full = self.Book.create({"name": "Stock plein", "quantity": 100, "needs_restock": True})
        # Exécute le code de l'action planifiée dans la transaction du test
        # (method_direct_trigger passe par le planificateur et son propre traitement).
        self.env.ref("odoo_snippets_demo.snippet_book_cron_low_stock").ir_actions_server_id.run()
        self.assertTrue(self.book.needs_restock)
        self.assertFalse(full.needs_restock)

    def test_report(self):
        html, _type = self.env["ir.actions.report"]._render_qweb_html(
            "odoo_snippets_demo.snippet_book_report_action", self.book.ids,
        )
        self.assertIn("Les Soleils des indépendances", html.decode())

    def test_view_inheritance(self):
        partner = self.env["res.partner"].create({"name": "Ahmadou Kourouma"})
        with Form(partner) as form:
            form.favorite_book_id = self.book
        self.assertEqual(partner.favorite_book_id, self.book)
        # Odoo 20 : le champ est inséré après le bloc des identifiants, pas dans la ligne de la TVA
        arch = etree.fromstring(self.env["res.partner"].get_view(view_type="form")["arch"])
        self.assertTrue(arch.xpath("//div[@name='identifiers']/following-sibling::field[@name='favorite_book_id']"))
        self.assertFalse(arch.xpath("//div[@id='vat_div']//field[@name='favorite_book_id']"))

    def test_french_field_labels(self):
        # Chaque champ ajouté au module doit avoir son libellé dans i18n/fr.po.
        self.env["res.lang"]._activate_lang("fr_FR")
        self.env["ir.module.module"]._load_module_terms(["odoo_snippets_demo"], ["fr_FR"])
        self.env.cr.execute(
            """
            SELECT f.model || '.' || f.name
              FROM ir_model_fields f
              JOIN ir_model_data d ON d.model = 'ir.model.fields' AND d.res_id = f.id
             WHERE d.module = 'odoo_snippets_demo' AND f.field_description->>'fr_FR' IS NULL
            """
        )
        self.assertEqual([row[0] for row in self.env.cr.fetchall()], [])
