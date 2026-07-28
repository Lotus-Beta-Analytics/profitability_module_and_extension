import json
from urllib.parse import quote

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError


RESOURCE_TYPES = [
    ("countries", "Countries"),
    ("currencies", "Currencies"),
    ("tax-categories", "Tax Categories"),
    ("payment-means", "Payment Means"),
    ("invoice-types", "Invoice Types"),
    ("services-codes", "Service Codes"),
    ("vat-exemptions", "VAT Exemptions"),
    ("hs-codes", "HS Codes"),
]


class NrsResource(models.Model):
    _name = "nrs.resource"
    _description = "NRS Reference Resource"
    _order = "resource_type, code"

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company,
        ondelete="cascade", index=True,
    )
    resource_type = fields.Selection(RESOURCE_TYPES, required=True, index=True)
    code = fields.Char(required=True, index=True)
    name = fields.Char(required=True)
    description = fields.Text()
    raw_data = fields.Text(readonly=True)
    active = fields.Boolean(default=True)
    synced_at = fields.Datetime(readonly=True)

    _sql_constraints = [
        (
            "nrs_resource_company_type_code_unique",
            "unique(company_id, resource_type, code)",
            "This NRS resource code already exists for the company.",
        ),
    ]

    def name_get(self):
        return [(record.id, "%s — %s" % (record.code, record.name)) for record in self]

    @api.model
    def sync_company_resources(self, company):
        company = company.sudo()
        if not company.nrs_webhook_url or not company.nrs_webhook_secret:
            raise UserError(_("Configure the NRS webhook URL and secret first."))
        headers = {
            "Accept": "application/json",
            "x-webhook-secret": company.nrs_webhook_secret,
            "x-erp-name": "Odoo 14",
        }
        total = 0
        for resource_type, _label in RESOURCE_TYPES:
            url = "%s/resources/%s" % (
                company.nrs_webhook_url.rstrip("/"),
                quote(resource_type),
            )
            try:
                response = requests.get(
                    url, headers=headers, timeout=max(company.nrs_timeout or 30, 1)
                )
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError) as error:
                raise UserError(
                    _("Could not synchronize NRS resource %(resource)s: %(error)s")
                    % {"resource": resource_type, "error": error}
                )
            seen = []
            for item in self._resource_items(payload):
                values = self._resource_values(item)
                if not values:
                    continue
                code, name, description = values
                record = self.sudo().search([
                    ("company_id", "=", company.id),
                    ("resource_type", "=", resource_type),
                    ("code", "=", code),
                ], limit=1)
                data = {
                    "company_id": company.id,
                    "resource_type": resource_type,
                    "code": code,
                    "name": name,
                    "description": description,
                    "raw_data": json.dumps(item, ensure_ascii=False, default=str),
                    "active": True,
                    "synced_at": fields.Datetime.now(),
                }
                record.write(data) if record else self.sudo().create(data)
                seen.append(code)
                total += 1
            if seen:
                self.sudo().search([
                    ("company_id", "=", company.id),
                    ("resource_type", "=", resource_type),
                    ("code", "not in", seen),
                ]).write({"active": False})
        return total

    @api.model
    def _resource_items(self, value):
        if isinstance(value, list):
            return value
        if not isinstance(value, dict):
            return []
        for key in ("data", "items", "results", "records", "content"):
            found = self._resource_items(value.get(key))
            if found:
                return found
        if value and all(isinstance(item, (str, int, float)) for item in value.values()):
            return [{"code": key, "description": item} for key, item in value.items()]
        return []

    @api.model
    def _resource_values(self, item):
        if isinstance(item, (str, int, float)):
            text = str(item)
            return text, text, text
        if not isinstance(item, dict):
            return None
        code = self._first(item, (
            "code", "id", "value", "key", "currency_code", "country_code",
            "alpha_2", "invoice_type_code", "payment_means_code",
            "tax_category_code", "hsn_code", "hs_code", "hscode", "service_code",
        ))
        if code is None:
            return None
        name = self._first(item, (
            "name", "description", "label", "title", "text", "value",
            "category", "product_category",
        )) or code
        description = self._first(item, (
            "description", "product_category", "category", "name", "label",
        )) or name
        return str(code), str(name), str(description)

    @staticmethod
    def _first(item, keys):
        return next((item[key] for key in keys if item.get(key) not in (None, "")), None)
