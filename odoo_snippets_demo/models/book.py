import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression

_logger = logging.getLogger(__name__)

LOW_STOCK_THRESHOLD = 5  # valeur par défaut, modifiable dans les Paramètres (exemple 26)
VAT_RATE = 0.18  # TVA de 18 % (Côte d'Ivoire, Sénégal) ; exemple simplifié


class SnippetBook(models.Model):
    _name = "snippet.book"
    _description = "Book (snippet demo)"
    _order = "name"

    name = fields.Char(required=True)
    isbn = fields.Char(string="ISBN")
    author_id = fields.Many2one("res.partner", string="Author")
    price = fields.Float(digits="Product Price")
    quantity = fields.Integer(string="Quantity in Stock")
    needs_restock = fields.Boolean(readonly=True, help="Set by the scheduled action.")

    # --- Champ calculé STOCKÉ ------------------------------------------------
    # store=True : la valeur est écrite en base, donc triable / filtrable / groupable.
    # @api.depends est obligatoire : il dit à l'ORM quand recalculer.
    total_value = fields.Float(compute="_compute_total_value", store=True)

    # --- Champ calculé NON STOCKÉ --------------------------------------------
    # Recalculé à chaque lecture, rien en base. Pas de recherche possible
    # sans méthode `search=` (voir _search_stock_status plus bas).
    stock_status = fields.Selection(
        [("out", "Out of stock"), ("low", "Low stock"), ("ok", "In stock")],
        compute="_compute_stock_status",
        search="_search_stock_status",
    )

    # --- Champ calculé MODIFIABLE (inverse=) ---------------------------------
    # Sans `inverse=`, un champ calculé est en lecture seule. La méthode
    # inverse reçoit la valeur saisie et met à jour les champs dont il dépend :
    # ici, saisir le prix TTC recalcule le prix HT (`price`). Dans un
    # formulaire, l'inverse ne s'exécute qu'à l'enregistrement (pas en direct).
    price_incl_vat = fields.Float(
        string="Price incl. VAT",
        digits="Product Price",
        compute="_compute_price_incl_vat",
        inverse="_inverse_price_incl_vat",
    )

    # --- Contraintes SQL (Odoo 18 : _sql_constraints) ------------------------
    # Vérifiées par PostgreSQL ; en Odoo 19, remplacées par `models.Constraint`.
    _sql_constraints = [
        ("isbn_unique", "UNIQUE(isbn)", "This ISBN already exists."),
        ("quantity_positive", "CHECK(quantity >= 0)", "Quantity cannot be negative."),
    ]

    @api.depends("price", "quantity")
    def _compute_total_value(self):
        for book in self:
            book.total_value = book.price * book.quantity

    @api.depends("quantity")
    def _compute_stock_status(self):
        threshold = self._get_low_stock_threshold()
        for book in self:
            if book.quantity <= 0:
                book.stock_status = "out"
            elif book.quantity < threshold:
                book.stock_status = "low"
            else:
                book.stock_status = "ok"

    # --- Recherche sur un champ calculé NON STOCKÉ ---------------------------
    # La méthode `search=` traduit la condition en domaine sur des champs
    # stockés. En Odoo 18, la méthode reçoit l'opérateur tel qu'écrit dans le
    # domaine (`=`, `!=`, `in`, `not in`) : il faut gérer chaque cas soi-même.
    # (En Odoo 19, `=` arrive normalisé en `in` et la négation est déduite.)
    def _search_stock_status(self, operator, value):
        if operator not in ("=", "!=", "in", "not in"):
            raise NotImplementedError(f"Unsupported operator {operator!r} on stock_status")
        threshold = self._get_low_stock_threshold()
        domains = {
            "out": [("quantity", "<=", 0)],
            "low": [("quantity", ">", 0), ("quantity", "<", threshold)],
            "ok": [("quantity", ">=", threshold)],
        }
        values = {value} if operator in ("=", "!=") else set(value)
        if operator in ("!=", "not in"):
            # Le statut vaut toujours out, low ou ok : la négation = les autres.
            values = set(domains) - values
        return expression.OR([domains[status] for status in values if status in domains])

    @api.depends("price")
    def _compute_price_incl_vat(self):
        for book in self:
            book.price_incl_vat = book.price * (1 + VAT_RATE)

    def _inverse_price_incl_vat(self):
        for book in self:
            book.price = book.price_incl_vat / (1 + VAT_RATE)

    # --- Onchange -------------------------------------------------------------
    # Uniquement dans le formulaire (pas lors d'un create() en Python).
    # Préférer un champ calculé quand c'est possible ; l'onchange sert ici à
    # nettoyer une saisie et à afficher un avertissement.
    @api.onchange("isbn")
    def _onchange_isbn(self):
        if not self.isbn:
            return
        self.isbn = self.isbn.replace("-", "").replace(" ", "")
        if len(self.isbn) not in (10, 13):
            return {
                "warning": {
                    "title": _("Check the ISBN"),
                    "message": _("An ISBN has 10 or 13 characters."),
                }
            }

    # --- Contrainte Python ----------------------------------------------------
    # Pour les règles impossibles à écrire en SQL ; levée à chaque create/write
    # touchant les champs listés.
    @api.constrains("price")
    def _check_price(self):
        for book in self:
            if book.price < 0:
                raise ValidationError(_("The price of “%s” cannot be negative.", book.name))

    # --- Méthode appelée par l'action planifiée (data/ir_cron.xml) -----------
    @api.model
    def _cron_flag_low_stock(self):
        threshold = self._get_low_stock_threshold()
        books = self.search([])
        low = books.filtered(lambda b: b.quantity < threshold)
        low.needs_restock = True
        (books - low).needs_restock = False
        _logger.info("Low stock check: %s book(s) to restock", len(low))

    # --- Nom affiché (display_name) et recherche par plusieurs champs --------
    # `_rec_names_search` : champs interrogés quand on tape dans un champ
    # many2one ou dans la barre de recherche (name_search). Ici, on retrouve un
    # livre par son titre OU par son ISBN.
    _rec_names_search = ["name", "isbn"]

    # `_compute_display_name` remplace l'ancien `name_get` (supprimé en 17) :
    # le nom affiché partout (many2one, fil d'Ariane) devient « Titre (ISBN) ».
    @api.depends("name", "isbn")
    def _compute_display_name(self):
        for book in self:
            book.display_name = f"{book.name} ({book.isbn})" if book.isbn else book.name

    # --- Multi-société : champ company_id + règle d'enregistrement -----------
    # Un livre appartient à une société (celle de l'utilisateur par défaut) ;
    # vide = partagé entre toutes les sociétés. La règle `ir.rule` de
    # security/snippet_book_security.xml filtre les lectures sur les sociétés
    # actives de l'utilisateur (`company_ids`, sélecteur de sociétés).
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, index=True)

    # --- Référence automatique (ir.sequence) à la création -------------------
    # La séquence `snippet.book` (data/ir_sequence.xml) donne LIV/00001,
    # LIV/00002… Elle est globale (sans société) : avec l'exemple 16, toutes
    # les sociétés partagent la même numérotation. `with_company` choisirait
    # une séquence propre à la société du livre s'il en existait une.
    reference = fields.Char(readonly=True, copy=False, index=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("reference"):
                vals["reference"] = (
                    self.env["ir.sequence"].with_company(vals.get("company_id")).next_by_code("snippet.book")
                    or _("New")
                )
        return super().create(vals_list)

    # --- Statistiques en base avec _read_group (GROUP BY) --------------------
    # `_read_group(domain, groupby, aggregates, having, order)` calcule les
    # agrégats dans PostgreSQL au lieu de lire chaque livre en Python, et
    # applique les droits et les règles d'enregistrement (exemple 16).
    # Il renvoie des tuples : valeurs des groupes puis agrégats, dans l'ordre
    # demandé ; un groupe many2one arrive en enregistrement (vide = sans auteur).
    # `__count` compte les lignes ; `having` filtre sur les agrégats.
    # Méthode publique : appelable en XML-RPC (voir scripts/xmlrpc_client.py).
    @api.model
    def get_stock_by_author(self, min_books=1):
        groups = self._read_group(
            [],
            groupby=["author_id"],
            aggregates=["__count", "quantity:sum", "total_value:sum"],
            having=[("__count", ">=", int(min_books))],
            order="total_value:sum desc",
        )
        return [
            {
                "author": author.display_name or _("No author"),
                "books": count,
                "quantity": quantity,
                "value": value,
            }
            for author, count, quantity, value in groups
        ]

    # --- Archivage (champ `active`) ------------------------------------------
    # Un champ nommé `active` suffit : `action_archive()` / `action_unarchive()`
    # existent déjà sur tous les modèles et le menu « Action » propose
    # Archiver / Désarchiver. Un livre archivé disparaît PARTOUT par défaut :
    # search(), name_search, _read_group (exemple 18), l'action planifiée
    # (exemple 7). Pour le voir quand même : with_context(active_test=False).
    # Les contraintes SQL (exemple 5) comptent aussi les livres archivés :
    # un ISBN archivé bloque toujours un nouveau livre avec le même ISBN.
    active = fields.Boolean(default=True)

    # --- Bouton intelligent : bouton `type="object"` qui renvoie une action ---
    # Le bouton du formulaire appelle la méthode Python du même nom ; si elle
    # renvoie un dictionnaire d'action, le client web l'ouvre (ici la liste des
    # livres du même auteur). Le compteur affiché sur le bouton est calculé
    # en UNE requête pour tous les livres avec _read_group (pas de
    # search_count par livre, qui ferait une requête par enregistrement).
    author_book_count = fields.Integer(compute="_compute_author_book_count")

    @api.depends("author_id")
    def _compute_author_book_count(self):
        counts = dict(
            self._read_group([("author_id", "in", self.author_id.ids)], ["author_id"], ["__count"])
        )
        for book in self:
            book.author_book_count = counts.get(book.author_id, 0)

    def action_view_author_books(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Books by %s", self.author_id.display_name),
            "res_model": "snippet.book",
            "view_mode": "list,form",
            "domain": [("author_id", "=", self.author_id.id)],
            # default_author_id : un livre créé depuis cette liste reçoit l'auteur.
            "context": {"default_author_id": self.author_id.id},
        }

    # --- Interdire une suppression (@api.ondelete) ---------------------------
    # La méthode est appelée par unlink() AVANT la suppression, sur tous les
    # livres à supprimer : une seule erreur annule tout. Préférer ce décorateur
    # à une surcharge de unlink() : avec at_uninstall=False, le contrôle est
    # ignoré quand on désinstalle le module (une surcharge bloquerait la
    # désinstallation). Convention de nommage : _unlink_except_<condition>.
    @api.ondelete(at_uninstall=False)
    def _unlink_except_in_stock(self):
        in_stock = self.filtered(lambda book: book.quantity > 0)
        if in_stock:
            raise UserError(
                _(
                    "Books still in stock cannot be deleted: %s. Archive them instead.",
                    ", ".join(in_stock.mapped("display_name")),
                )
            )

    # --- Action serveur dans le menu « Action » (data/ir_actions_server.xml) -
    # L'action appelle cette méthode sur les livres cochés dans la liste
    # (`records`). Elle fixe l'état, elle ne l'inverse pas : la relancer sur
    # une sélection mixte donne toujours le même résultat.
    state = fields.Selection(
        [("available", "Available"), ("to_order", "To order"), ("discontinued", "Discontinued")],
        string="Status",
        default="available",
        required=True,
        index=True,
    )

    def action_discontinue(self):
        self.write({"state": "discontinued"})

    # --- Lire un réglage de la page Paramètres -------------------------------
    # Le champ est dans models/res_config_settings.py ; sa valeur est rangée
    # dans `ir.config_parameter`, une table clé / valeur commune à toutes les
    # sociétés. sudo() : seuls les administrateurs peuvent lire cette table,
    # alors que tout utilisateur affiche l'état du stock ; la clé est fixe et
    # seul un nombre sort de la méthode.
    # `get_param` renvoie du texte dès qu'une valeur est enregistrée : int().
    # max(1, ...) : avec 0, un livre épuisé serait aussi « en stock ».
    # À appeler une fois par méthode, pas une fois par livre.
    @api.model
    def _get_low_stock_threshold(self):
        params = self.env["ir.config_parameter"].sudo()
        return max(1, int(params.get_param("odoo_snippets_demo.low_stock_threshold", LOW_STOCK_THRESHOLD)))
