from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    nrs_webhook_url = fields.Char(
        string="NRS Webhook URL",
        help="Full URL ending in /api/webhooks/erp/<organization-id>.",
    )
    nrs_webhook_secret = fields.Char(
        string="NRS Webhook Secret",
        groups="base.group_system",
        copy=False,
    )
    nrs_callback_secret = fields.Char(
        string="NRS Callback and Sync Secret",
        groups="base.group_system",
        copy=False,
        help="Bearer token expected by the Odoo callback and invoice export endpoints.",
    )
    nrs_default_action = fields.Selection(
        [
            ("SYNC_ONLY", "Synchronize only"),
            ("VALIDATE", "Validate"),
            ("SIGN", "Sign"),
            ("SIGN_AND_TRANSMIT", "Sign and transmit"),
        ],
        string="NRS Default Action",
        default="SYNC_ONLY",
        required=True,
        help="Legacy setting. Odoo invoice submissions are always imported as portal drafts.",
    )
    nrs_auto_send = fields.Boolean(
        string="Send invoices automatically",
        help="Send customer invoices and credit notes after they are posted.",
    )
    nrs_timeout = fields.Integer(
        string="NRS Request Timeout",
        default=30,
        help="Maximum number of seconds to wait for the webhook.",
    )
