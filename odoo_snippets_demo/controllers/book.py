from odoo import http
from odoo.http import request

MAX_LIMIT = 100


class SnippetBookController(http.Controller):
    # --- Route HTTP qui renvoie du JSON, protégée par une clé API ------------
    # auth="bearer" : l'appelant envoie sa clé API dans l'en-tête Authorization
    # (la clé se crée dans Préférences, onglet Sécurité). Sans clé valable : 401.
    #   curl -H "Authorization: Bearer <clé>" "http://localhost:8069/snippets/books?status=low"
    # Odoo 20 : `bearer_scope` est obligatoire ; "rpc" est la portée des clés
    # créées dans le profil de l'utilisateur.
    # type="http" + make_json_response : du JSON simple pour l'appelant, sans
    # l'enveloppe JSON-RPC des routes type="jsonrpc" ("json" avant Odoo 19).
    # methods=["GET"] et readonly=True : la route ne fait que lire.
    @http.route("/snippets/books", type="http", auth="bearer", bearer_scope="rpc", methods=["GET"], readonly=True)
    def list_books(self, status=None, limit="20", **kwargs):
        # Les paramètres de l'URL sont du texte écrit par l'appelant : les
        # vérifier un par un, ne jamais en faire un domaine tel quel.
        Book = request.env["snippet.book"]
        domain = []
        if status is not None:
            if status not in dict(Book._fields["stock_status"].selection):
                return request.make_json_response({"error": "Unknown status."}, status=400)
            domain = [("stock_status", "=", status)]
        try:
            limit = min(max(int(limit), 1), MAX_LIMIT)
        except ValueError:
            return request.make_json_response({"error": "limit must be a number."}, status=400)
        # Pas de sudo() : request.env est celui du propriétaire de la clé, donc
        # ses droits et la règle multi-société (exemple 16) s'appliquent.
        books = Book.search(domain, limit=limit)
        return request.make_json_response([
            {
                "reference": book.reference,
                "name": book.name,
                "isbn": book.isbn or None,
                "price": book.price,
                "quantity": book.quantity,
                "status": book.stock_status,
            }
            for book in books
        ])
