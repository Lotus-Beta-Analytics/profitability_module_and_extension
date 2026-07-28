import json
import logging
import uuid

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = "account.move"

    nrs_status = fields.Selection(
        [
            ("not_sent", "Not sent"),
            ("processing", "Processing"),
            ("draft", "Synchronized"),
            ("validated", "Validated"),
            ("signed", "Signed"),
            ("transmitted", "Transmitted"),
            ("failed", "Failed"),
        ],
        string="NRS Status",
        default="not_sent",
        copy=False,
        tracking=True,
    )
    nrs_irn = fields.Char(string="NRS IRN", copy=False, readonly=True, index=True)
    nrs_event_id = fields.Char(string="NRS Event ID", copy=False, readonly=True, index=True)
    nrs_last_response = fields.Text(string="NRS Last Response", copy=False, readonly=True)
    nrs_error = fields.Text(string="NRS Error", copy=False, readonly=True)
    nrs_sent_at = fields.Datetime(string="Sent to NRS", copy=False, readonly=True)
    nrs_billing_reference_irn = fields.Char(
        string="Original Invoice IRN",
        copy=False,
        help="Required by NRS for credit and debit notes.",
    )
    nrs_billing_reference_date = fields.Date(
        string="Original Invoice Date",
        copy=False,
        help="Issue date of the invoice adjusted by this note.",
    )

    def action_post(self):
        result = super().action_post()
        for move in self.filtered(
            lambda item: item.company_id.nrs_auto_send
            and item.move_type in ("out_invoice", "out_refund")
        ):
            move.action_send_to_nrs()
        return result

    def action_send_to_nrs(self):
        self.ensure_one()
        return self._send_to_nrs("SYNC_ONLY")

    @api.onchange("reversed_entry_id")
    def _onchange_nrs_billing_reference(self):
        for move in self.filtered(lambda item: item.move_type == "out_refund"):
            origin = move.reversed_entry_id
            if origin:
                move.nrs_billing_reference_irn = origin.nrs_irn
                move.nrs_billing_reference_date = origin.invoice_date

    def action_nrs_sync(self):
        self.ensure_one()
        return self._send_to_nrs("SYNC_ONLY")

    def _send_to_nrs(self, action):
        self.ensure_one()
        if self.state != "posted":
            raise UserError(_("The invoice must be posted before it can be sent to NRS."))
        if self.move_type not in ("out_invoice", "out_refund"):
            raise UserError(_("Only customer invoices and customer credit notes can be sent to NRS."))

        company = self.company_id.sudo()
        if not company.nrs_webhook_url or not company.nrs_webhook_secret:
            raise UserError(_("Configure the NRS webhook URL and secret in Accounting Settings."))
        if not company.nrs_webhook_url.lower().startswith(("http://", "https://")):
            raise ValidationError(_("The NRS webhook URL must start with http:// or https://."))

        event_id = self.nrs_event_id or str(uuid.uuid4())
        self.write({
            "nrs_event_id": event_id,
            "nrs_status": "processing",
            "nrs_error": False,
        })
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-webhook-secret": company.nrs_webhook_secret,
            "x-erp-event-id": event_id,
            "x-erp-name": "Odoo 14",
            "x-invoice-action": action,
        }
        try:
            response = requests.post(
                company.nrs_webhook_url,
                json=self._nrs_invoice_payload(),
                headers=headers,
                timeout=max(company.nrs_timeout or 30, 1),
            )
            try:
                body = response.json()
            except ValueError:
                body = {"error": response.text or _("NRS returned an empty response.")}
            if not response.ok:
                message = body.get("error") if isinstance(body, dict) else False
                raise UserError(
                    _("NRS rejected the invoice (HTTP %s): %s")
                    % (response.status_code, message or response.reason)
                )
        except requests.RequestException as error:
            message = _("Could not reach the NRS webhook: %s") % error
            self.write({"nrs_status": "failed", "nrs_error": message})
            _logger.warning("NRS webhook request failed for invoice %s: %s", self.name, error)
            raise UserError(message)
        except UserError as error:
            self.write({
                "nrs_status": "failed",
                "nrs_error": error.args[0] if error.args else str(error),
                "nrs_last_response": json.dumps(body, ensure_ascii=False, default=str),
            })
            raise

        values = self._nrs_result_values(body, action)
        values.update({
            "nrs_last_response": json.dumps(body, ensure_ascii=False, default=str),
            "nrs_sent_at": fields.Datetime.now(),
            "nrs_error": body.get("error") if isinstance(body, dict) else False,
        })
        self.write(values)
        self.message_post(
            body=_("NRS webhook completed with status: %s") % self.nrs_status.replace("_", " ").title()
        )
        return True

    def _nrs_result_values(self, body, action=None):
        status = str(body.get("status", "")).upper() if isinstance(body, dict) else ""
        status_map = {
            "SYNC_ONLY": "draft",
            "VALIDATE": "validated",
            "SIGN": "signed",
            "SIGN_AND_TRANSMIT": "transmitted",
        }
        if status in ("FAILED", "CALLBACK_FAILED"):
            nrs_status = "failed"
        else:
            nrs_status = status_map.get(action, self.nrs_status)
        irn = body.get("irn") if isinstance(body, dict) else False
        return {
            "nrs_status": nrs_status,
            "nrs_irn": irn or self.nrs_irn,
        }

    def _nrs_invoice_payload(self):
        self.ensure_one()
        currency = self.currency_id.name
        invoice_lines = self.invoice_line_ids.filtered(lambda line: not line.display_type)
        tax_subtotals = []
        lines = []
        for line in invoice_lines:
            tax_details = line.tax_ids.compute_all(
                line.price_unit,
                currency=self.currency_id,
                quantity=line.quantity,
                product=line.product_id,
                partner=self.partner_id,
                is_refund=self.move_type == "out_refund",
            )
            line_tax = sum(tax["amount"] for tax in tax_details["taxes"])
            rate = sum(line.tax_ids.mapped("amount")) if line.tax_ids else 0.0
            category_resource = (
                line.nrs_tax_category_id
                or line.product_id.nrs_tax_category_id
            )
            category = category_resource.code if category_resource else None
            exemption = (
                line.nrs_vat_exemption_id.code
                or line.product_id.nrs_vat_exemption_id.code
                or line.nrs_vat_exemption_code
            )
            tax_subtotals.append({
                "taxable_amount": self._nrs_money(line.price_subtotal),
                "tax_amount": self._nrs_money(line_tax),
                "tax_category": {"id": category, "percent": rate},
                "vat_exemption_code": exemption if not rate else None,
            })
            product = line.product_id
            classification_resource = product.nrs_classification_id
            classification = (
                classification_resource.code
                or product.default_code
                or product.barcode
                or "UNCLASSIFIED"
            )
            lines.append({
                "hsn_code": classification,
                "product_category": (
                    classification_resource.description
                    or classification_resource.name
                    or product.categ_id.display_name
                    or "General"
                ),
                "invoiced_quantity": line.quantity,
                "line_extension_amount": self._nrs_money(line.price_subtotal),
                "line_discount": self._nrs_money(
                    line.quantity * line.price_unit * line.discount / 100
                ),
                "vat_exemption_code": exemption if not rate else None,
                "item": {
                    "name": line.name or product.display_name,
                    "description": product.description_sale or line.name or "",
                },
                "price": {
                    "price_amount": self._nrs_money(line.price_unit),
                    "base_quantity": 1,
                    "price_unit": "%s per 1" % currency,
                },
            })

        payload = {
            "invoice_reference": self.name,
            "issue_date": fields.Date.to_string(self.invoice_date or fields.Date.context_today(self)),
            "due_date": fields.Date.to_string(self.invoice_date_due) if self.invoice_date_due else None,
            "invoice_type_code": "381" if self.move_type == "out_refund" else "380",
            "payment_status": self._nrs_payment_status(),
            "document_currency_code": currency,
            "tax_currency_code": currency,
            "fx_rate": self._nrs_fx_rate(),
            "accounting_supplier_party": self._nrs_party(self.company_id.partner_id),
            "accounting_customer_party": self._nrs_party(
                self.partner_id.commercial_partner_id
            ),
            "tax_total": [{
                "tax_amount": self._nrs_money(self.amount_tax),
                "tax_subtotal": tax_subtotals,
            }],
            "legal_monetary_total": {
                "line_extension_amount": self._nrs_money(self.amount_untaxed),
                "tax_exclusive_amount": self._nrs_money(self.amount_untaxed),
                "tax_inclusive_amount": self._nrs_money(self.amount_total),
                "payable_amount": self._nrs_money(self.amount_total),
            },
            "invoice_line": lines,
        }
        if self.move_type == "out_refund":
            origin = self.reversed_entry_id
            reference_irn = self.nrs_billing_reference_irn or (
                origin.nrs_irn if origin else False
            )
            reference_date = self.nrs_billing_reference_date or (
                origin.invoice_date if origin else False
            )
            if reference_irn or reference_date:
                payload["billing_reference"] = [{
                    "irn": reference_irn or None,
                    "issue_date": (
                        fields.Date.to_string(reference_date)
                        if reference_date else None
                    ),
                }]
        if self.invoice_payment_term_id:
            payload["payment_terms_note"] = self.invoice_payment_term_id.name
        customer = self.partner_id.commercial_partner_id
        payload["buyer_type"] = customer.nrs_buyer_type or (
            "B2B" if customer.vat else "B2C"
        )
        if customer.nrs_payment_means_id:
            payload["payment_means"] = [{
                "payment_means_code": customer.nrs_payment_means_id.code,
                "payment_due_date": fields.Date.to_string(
                    self.invoice_date_due or self.invoice_date
                ),
            }]
        return {key: value for key, value in payload.items() if value is not None}

    def _nrs_party(self, partner):
        country_code = partner.country_id.code or "NG"
        tin = (partner.vat or "").strip()
        return {
            "party_id": partner.nrs_entity_id or None,
            "party_name": partner.name or "",
            "tin": tin,
            "email": partner.email or "",
            "telephone": partner.phone or partner.mobile or "",
            "postal_address": {
                "street_name": " ".join(filter(None, [partner.street, partner.street2])),
                "city_name": partner.city or "",
                "postal_zone": partner.zip or "",
                "country": country_code,
            },
        }

    def _nrs_payment_status(self):
        return {
            "paid": "PAID",
            "in_payment": "PENDING",
            "not_paid": "PENDING",
            "partial": "PENDING",
            "reversed": "REJECTED",
        }.get(self.payment_state, "PENDING")

    def _nrs_money(self, value):
        return float_round(value, precision_rounding=self.currency_id.rounding)

    def _nrs_fx_rate(self):
        if self.currency_id.name == "NGN":
            return 1.0
        ngn = self.env["res.currency"].search([("name", "=", "NGN")], limit=1)
        if not ngn:
            return None
        return self.currency_id._convert(
            1.0,
            ngn,
            self.company_id,
            self.invoice_date or fields.Date.context_today(self),
        )


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    nrs_vat_exemption_code = fields.Char(
        string="NRS VAT Exemption Code",
        help="Optional NRS VAT exemption code for this invoice line.",
    )
    nrs_vat_exemption_id = fields.Many2one(
        "nrs.resource",
        string="NRS VAT Exemption",
        domain="[('company_id', '=', company_id), ('resource_type', '=', 'vat-exemptions')]",
        help="Optional VAT exemption synchronized from the NRS resource API.",
    )
    nrs_tax_category_id = fields.Many2one(
        "nrs.resource",
        string="NRS Tax Category",
        domain="[('company_id', '=', company_id), ('resource_type', '=', 'tax-categories')]",
        help="Tax category code synchronized from the NRS resource API.",
    )

    @api.onchange("product_id")
    def _onchange_product_nrs_resources(self):
        for line in self:
            if line.product_id:
                line.nrs_tax_category_id = line.product_id.nrs_tax_category_id
                if not line.nrs_vat_exemption_id:
                    line.nrs_vat_exemption_id = (
                        line.product_id.nrs_vat_exemption_id
                    )

    @api.onchange("nrs_vat_exemption_id")
    def _onchange_nrs_vat_exemption_id(self):
        for line in self.filtered("nrs_vat_exemption_id"):
            line.nrs_vat_exemption_code = False
