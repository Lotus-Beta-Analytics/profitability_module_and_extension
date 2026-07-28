{
    "name": "NRS E-Invoice Connector",
    "version": "14.0.1.0.0",
    "summary": "Send Odoo invoices to the NRS gateway webhook",
    "category": "Accounting/Accounting",
    "license": "LGPL-3",
    "depends": ["account", "product"],
    "data": [
        "security/ir.model.access.csv",
        "security/nrs_resource_security.xml",
        "views/res_config_settings_views.xml",
        "views/nrs_resource_views.xml",
        "views/product_template_views.xml",
        "views/res_partner_views.xml",
        "views/account_move_views.xml",
    ],
    "installable": True,
    "application": False,
}
