from odoo import fields, models, tools
from odoo.tools import SQL


class SnippetAuthorReport(models.Model):
    # --- Modèle en lecture seule sur une vue SQL (_auto = False) -------------
    # Utile quand une analyse croise plusieurs tables : ici le stock des livres
    # et le nombre de contacts qui les préfèrent (exemple 9). Pour une seule
    # table, _read_group (exemple 18) ou une vue pivot (exemple 19) suffisent.
    _name = "snippet.author.report"
    _description = "Author statistics (snippet demo)"
    _auto = False  # Odoo ne crée pas de table : init() crée la vue
    _rec_name = "author_id"
    _order = "book_count desc, id"

    # Champs lus par la vue : Odoo écrit leurs changements en attente en base
    # avant d'interroger la vue.
    _depends = {
        "snippet.book": ["active", "author_id", "company_id", "quantity", "total_value"],
        "res.partner": ["active", "favorite_book_id"],
    }

    author_id = fields.Many2one("res.partner", string="Author", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    book_count = fields.Integer(string="Books", readonly=True)
    quantity = fields.Integer(string="Quantity in Stock", readonly=True)
    total_value = fields.Float(readonly=True)
    fan_count = fields.Integer(string="Fans", readonly=True)

    # La vue contourne l'ORM : pas de filtre `active` implicite (à écrire dans
    # le WHERE) et aucune règle du modèle snippet.book. D'où company_id dans la
    # vue et une règle multi-société propre à ce modèle (dossier security/).
    # La colonne `id` est obligatoire et doit être unique.
    # Les fans sont comptés dans une sous-requête : une jointure directe
    # compterait plusieurs fois le stock d'un livre qui a plusieurs fans.
    # ::integer : SUM d'un COUNT renvoie un numeric, lu 2.0 au lieu de 2.
    def _query(self):
        return SQL("""
            SELECT MIN(book.id) AS id,
                   book.author_id,
                   book.company_id,
                   COUNT(*) AS book_count,
                   SUM(book.quantity) AS quantity,
                   SUM(book.total_value) AS total_value,
                   COALESCE(SUM(fan.fan_count), 0)::integer AS fan_count
              FROM snippet_book book
         LEFT JOIN (
                    SELECT favorite_book_id, COUNT(*) AS fan_count
                      FROM res_partner
                     WHERE active AND favorite_book_id IS NOT NULL
                  GROUP BY favorite_book_id
                   ) fan ON fan.favorite_book_id = book.id
             WHERE book.active AND book.author_id IS NOT NULL
          GROUP BY book.author_id, book.company_id
        """)

    # Appelée à l'installation et à chaque mise à jour du module.
    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(SQL("CREATE VIEW %s AS (%s)", SQL.identifier(self._table), self._query()))
