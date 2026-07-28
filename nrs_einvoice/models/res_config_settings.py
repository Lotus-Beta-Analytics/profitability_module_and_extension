from odoo import _, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    nrs_webhook_url = fields.Char(related="company_id.nrs_webhook_url", readonly=False)
    nrs_webhook_secret = fields.Char(related="company_id.nrs_webhook_secret", readonly=False)
    nrs_callback_secret = fields.Char(related="company_id.nrs_callback_secret", readonly=False)
    nrs_default_action = fields.Selection(related="company_id.nrs_default_action", readonly=False)
    nrs_auto_send = fields.Boolean(related="company_id.nrs_auto_send", readonly=False)
    nrs_timeout = fields.Integer(related="company_id.nrs_timeout", readonly=False)

    def action_nrs_sync_resources(self):
        self.ensure_one()
        count = self.env["nrs.resource"].sync_company_resources(self.company_id)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("NRS resources synchronized"),
                "message": _("%s catalogue entries are available for mapping.") % count,
                "type": "success",
                "sticky": False,
            },
        }
