from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    nrs_entity_id = fields.Char(
        string="NRS Entity ID",
        help="Identifier returned by the NRS entity service for this customer.",
    )
    nrs_buyer_type = fields.Selection(
        [
            ("B2B", "Business to Business"),
            ("B2C", "Business to Consumer"),
            ("GOVERNMENT", "Government"),
            ("EXPORT", "Export"),
        ],
        string="NRS Buyer Type",
        default="B2B",
    )
    nrs_payment_means_id = fields.Many2one(
        "nrs.resource",
        string="Default NRS Payment Means",
        domain="[('company_id', '=', company_id), ('resource_type', '=', 'payment-means')]",
    )
