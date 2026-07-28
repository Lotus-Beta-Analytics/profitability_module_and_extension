import hmac
import json

from odoo import http
from odoo.http import request
from werkzeug.wrappers import Response


class NrsWebhookController(http.Controller):

    @http.route(
        "/nrs/invoices",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def nrs_invoice_export(self, **kwargs):
        company = self._company_for_bearer_token()
        if not company:
            return self._json_response(
                {"invoices": [], "errors": [], "error": "Invalid sync secret"},
                401,
            )

        try:
            limit = int(kwargs.get("limit", 100))
        except (TypeError, ValueError):
            return self._json_response(
                {"invoices": [], "errors": [], "error": "limit must be an integer"},
                400,
            )
        limit = min(max(limit, 1), 1000)
        moves = request.env["account.move"].sudo().search(
            [
                ("company_id", "=", company.id),
                ("state", "=", "posted"),
                ("move_type", "in", ("out_invoice", "out_refund")),
            ],
            order="write_date asc, id asc",
            limit=limit,
        )

        invoices = []
        errors = []
        for move in moves:
            try:
                invoices.append(move._nrs_invoice_payload())
            except Exception as error:  # one invalid invoice must not block the batch
                errors.append({
                    "reference": move.name,
                    "error": str(error),
                })
        return self._json_response(
            {
                "invoices": invoices,
                "errors": errors,
                "count": len(invoices),
                "skipped": len(errors),
            },
            200,
        )

    @http.route(
        "/nrs/webhook/callback",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def nrs_webhook_callback(self, **kwargs):
        payload = request.httprequest.get_json(silent=True) or {}
        company = self._company_for_bearer_token()
        if not company:
            return self._json_response({"ok": False, "error": "Invalid callback secret"}, 401)

        event_id = payload.get("erp_event_id")
        move = request.env["account.move"].sudo().search([
            ("company_id", "=", company.id),
            ("nrs_event_id", "=", event_id),
        ], limit=1)
        if not move:
            return self._json_response({"ok": False, "error": "Unknown ERP event ID"}, 404)

        action = str(payload.get("action") or "").upper()
        values = move._nrs_result_values(payload, action)
        values.update({
            "nrs_last_response": json.dumps(payload, ensure_ascii=False, default=str),
            "nrs_error": payload.get("error") or False,
        })
        move.write(values)
        return self._json_response({"ok": True}, 200)

    def _company_for_bearer_token(self):
        authorization = request.httprequest.headers.get("Authorization", "")
        supplied_secret = (
            authorization[7:].strip()
            if authorization.lower().startswith("bearer ")
            else ""
        )
        if not supplied_secret:
            return None
        companies = request.env["res.company"].sudo().search([
            ("nrs_callback_secret", "!=", False),
        ])
        return next(
            (
                item for item in companies
                if hmac.compare_digest(item.nrs_callback_secret or "", supplied_secret)
            ),
            None,
        )

    def _json_response(self, body, status):
        return Response(
            json.dumps(body),
            status=status,
            content_type="application/json",
        )
