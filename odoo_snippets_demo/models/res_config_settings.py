from odoo import fields, models

from .book import LOW_STOCK_THRESHOLD


class ResConfigSettings(models.TransientModel):
    # --- Réglage dans la page Paramètres -------------------------------------
    # res.config.settings est un assistant : rien n'y reste enregistré. Avec
    # `config_parameter`, Odoo lit et écrit lui-même la clé correspondante de
    # `ir.config_parameter`, sans get_values() ni set_values() à écrire.
    # La clé commence par le nom du module pour éviter les collisions.
    # Lecture côté métier : _get_low_stock_threshold() dans models/book.py.
    # needs_restock (exemple 7) ne suit le nouveau seuil qu'au prochain passage
    # de l'action planifiée ; stock_status, non stocké, le suit tout de suite.
    _inherit = "res.config.settings"

    snippet_low_stock_threshold = fields.Integer(
        string="Low Stock Threshold",
        config_parameter="odoo_snippets_demo.low_stock_threshold",
        default=LOW_STOCK_THRESHOLD,
    )
