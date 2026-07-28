from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    nrs_classification_id = fields.Many2one(
        "nrs.resource",
        string="NRS HSN / Service Code",
        domain="[('company_id', '=', company_id), ('resource_type', 'in', ('hs-codes', 'services-codes'))]",
    )
    nrs_tax_category_id = fields.Many2one(
        "nrs.resource",
        string="NRS Tax Category",
        domain="[('company_id', '=', company_id), ('resource_type', '=', 'tax-categories')]",
    )
    nrs_vat_exemption_id = fields.Many2one(
        "nrs.resource",
        string="NRS VAT Exemption",
        domain="[('company_id', '=', company_id), ('resource_type', '=', 'vat-exemptions')]",
    )
