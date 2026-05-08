from odoo import models, fields, api
import logging

_logger = logging.getLogger(__name__)


class ProjectEnhancement(models.Model):
    _inherit = 'project.project'

    delivered_hours = fields.Float(
        string="Delivered Hours",
        compute="_compute_profitability",
        store=True,
        digits=(16, 4),
        help="Actual hours logged via timesheets (qty_delivered from SO lines)"
    )

    total_hours = fields.Float(
        string="Total Hours",
        compute="_compute_profitability",
        store=True,
        help="Total planned hours from SO lines (product_uom_qty)"
    )

    total_revenue = fields.Float(
        string="Total Selling Price",
        compute="_compute_profitability",
        store=True,
        currency_field="currency_id"
    )

    total_cost = fields.Float(
        string="Total Internal Cost",
        compute="_compute_profitability",
        store=True,
        currency_field="currency_id"
    )

    total_project_cost = fields.Float(
        string="Total Project Cost",
        compute="_compute_profitability",
        store=True,
        currency_field="currency_id",
        help="Total Internal Cost + Total Expenses"
    )

    profit = fields.Float(
        string="Profit",
        compute="_compute_profitability",
        store=True,
        currency_field="currency_id"
    )

    total_profit = fields.Float(
        string="Total Profit",
        compute="_compute_profitability",
        store=True,
        currency_field="currency_id"
    )

    profit_margin = fields.Float(
        string="Profit Margin %",
        compute="_compute_profitability",
        store=True,
        digits=(16, 2)
    )

    @api.depends(
        # Depend on timesheet changes
        'analytic_account_id.line_ids.unit_amount',
        'analytic_account_id.line_ids.so_line',
        'analytic_account_id.line_ids.task_id',

        # Depend on task changes
        'task_ids.timesheet_ids.unit_amount',
        'task_ids.average_timesheet_hours',
        'task_ids.total_timesheet_hours',

        # Depend on sale order line changes
        'sale_order_id.order_line.product_uom_qty',
        'sale_order_id.order_line.qty_delivered',
        'sale_order_id.order_line.price_subtotal',
        'sale_order_id.order_line.cost_per_hour',
        'sale_order_id.order_line.total_cost',

        # Depend on sale order profitability
        'sale_order_id.total_revenue',
        'sale_order_id.total_cost',
        'sale_order_id.profit',
        'sale_order_id.profit_margin',

        # Depend on total_expenses field (your existing field)
        'total_expenses',
    )
    def _compute_profitability(self):
        for project in self:
            _logger.info(f"Computing profitability for project {project.name} (ID: {project.id})")

            # Initialize values
            total_hours = 0.0
            delivered_hours = 0.0
            total_revenue = 0.0
            total_internal_cost = 0.0  # Renamed from total_cost for clarity

            if project.sale_order_id:
                order = project.sale_order_id

                # Get all SO lines for this project
                lines = order.order_line.filtered(lambda l: not l.display_type)
                _logger.info(f"Found {len(lines)} SO lines for project")

                # Calculate based on SO lines
                for line in lines:
                    # 1. Total Hours = sum of product_uom_qty
                    total_hours += line.product_uom_qty

                    # 2. Delivered Hours = sum of qty_delivered
                    delivered_hours += line.qty_delivered

                    # 3. Total Revenue = sum of price_subtotal
                    total_revenue += line.price_subtotal

                    # 4. Total Internal Cost = sum of total_cost from SO lines
                    # This is calculated as: qty_delivered × cost_per_hour
                    total_internal_cost += line.total_cost

                    _logger.info(f"SO Line {line.id}: "
                                 f"product_uom_qty={line.product_uom_qty}, "
                                 f"qty_delivered={line.qty_delivered}, "
                                 f"price_subtotal={line.price_subtotal}, "
                                 f"total_cost={line.total_cost}")

                _logger.info(f"Project totals from SO lines: "
                             f"total_hours={total_hours}, "
                             f"delivered_hours={delivered_hours}, "
                             f"total_revenue={total_revenue}, "
                             f"total_internal_cost={total_internal_cost}")

                # Get Total Expenses (your existing field)
                total_expenses = project.total_expenses or 0.0
                _logger.info(f"Project total_expenses: {total_expenses}")

                # Calculate Total Project Cost (Internal Cost + Expenses)
                total_project_cost = total_internal_cost + total_expenses

                # Calculate Profit (Revenue - ALL costs including expenses)
                profit = total_revenue - total_project_cost

                # Calculate Profit Margin
                profit_margin = (profit / total_revenue * 100) if total_revenue > 0 else 0.0

                # Update project fields
                project.total_hours = total_hours
                project.delivered_hours = delivered_hours
                project.total_revenue = total_revenue
                project.total_cost = total_internal_cost  # This is just internal cost
                project.total_project_cost = total_project_cost  # This includes expenses
                project.profit = profit
                project.total_profit = profit
                project.profit_margin = profit_margin

                _logger.info(f"Updated project: "
                             f"total_project_cost={total_project_cost}, "
                             f"profit={profit}, "
                             f"margin={profit_margin}%")
            else:
                # No sale order linked
                total_expenses = project.total_expenses or 0.0
                total_project_cost = 0.0 + total_expenses

                project.total_hours = 0.0
                project.delivered_hours = 0.0
                project.total_revenue = 0.0
                project.total_cost = 0.0
                project.total_project_cost = total_project_cost
                project.profit = 0.0 - total_project_cost  # Negative if there are expenses
                project.total_profit = 0.0 - total_project_cost
                project.profit_margin = 0.0