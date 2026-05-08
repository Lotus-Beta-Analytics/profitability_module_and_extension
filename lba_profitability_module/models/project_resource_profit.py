# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
import logging

_logger = logging.getLogger(__name__)


from threading import local
_sync_lock = local()



class ProjectResourceProfit(models.Model):
    _name = 'project.resource.profit'
    _description = 'Per-resource profitability row for a Project'
    _order = 'employee_id'

    project_id = fields.Many2one('project.project', string='Project', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    selling_price_per_hour = fields.Float(string='Selling Price / Hour', digits='Product Price')
    cost_per_hour = fields.Float(string='Cost / Hour', digits='Product Price')
    expected_hours = fields.Float(string='Expected / Assigned Hours')   # from task.planned_hours
    time_spent = fields.Float(string='Time Spent (Timesheets)')         # from sale.order.line.qty_delivered distribution
    other_expenses = fields.Monetary(string='Other Expenses', currency_field='company_currency_id')
    cost_incurred = fields.Monetary(string='Cost Incurred', currency_field='company_currency_id')
    total_cost = fields.Monetary(string='Total Cost', currency_field='company_currency_id')
    selling_total = fields.Monetary(string='Selling Amount', currency_field='company_currency_id')
    profit = fields.Monetary(string='Profit', currency_field='company_currency_id')
    profit_margin = fields.Float(string='Profit Margin (%)')
    company_currency_id = fields.Many2one('res.currency', string='Currency', related='project_id.currency_id', readonly=True)

    @api.model
    def _calc_for_project(self, project):
        """
        Optimized calculation for 'project.resource.profit'.
        Formulas:
        - Selling Total = product_uom_qty (Expected) * SO Unit Price
        - Cost Incurred = time spent (Delivered) * SO Unit Price
        - Profit = Selling Total - Cost Incurred
        - Profit Margin = (Profit / Cost Incurred) * 100
        """
        env = self.env
        if not project or not project.exists():
            return []

        # 1. Map Rates and Expected Quantities from the Sales Order
        so_rates = {}
        if project.sale_order_id:
            for line in project.sale_order_id.order_line.filtered(lambda l: not l.display_type):
                so_rates[line.product_id.id] = {
                    'unit_price': line.price_unit,
                    'expected_qty': line.product_uom_qty,
                    'so_line_id': line.id
                }

        employee_data = {}

        # 2. Pull ACTUAL Timesheets (The 4.12 hours)
        timesheets = env['account.analytic.line'].search([('project_id', '=', project.id)])

        for ts in timesheets:
            if not ts.employee_id:
                continue

            emp_id = ts.employee_id.id
            if emp_id not in employee_data:
                # Default values
                current_unit_price = 0.0
                current_expected_h = 0.0

                # Priority 1: From the SO Line linked directly to this timesheet
                if ts.so_line:
                    current_unit_price = ts.so_line.price_unit
                    current_expected_h = ts.so_line.product_uom_qty
                # Priority 2: Fallback to the first available rate in the project SO
                elif so_rates:
                    first_rate = list(so_rates.values())[0]
                    current_unit_price = first_rate['unit_price']
                    current_expected_h = first_rate['expected_qty']

                employee_data[emp_id] = {
                    'employee_obj': ts.employee_id,
                    'unit_price': current_unit_price,
                    'expected_hours': current_expected_h,
                    'time_spent': 0.0,
                }

            employee_data[emp_id]['time_spent'] += ts.unit_amount

        # 3. Final Calculation and Row Building
        rows = []

        for emp_id, data in employee_data.items():
            unit_price = data['unit_price']
            expected_h = data['expected_hours']
            time_spent = data['time_spent']

            selling_total = expected_h * unit_price
            cost_incurred = time_spent * unit_price
            profit = selling_total - cost_incurred

            margin = (profit / cost_incurred * 100) if cost_incurred > 0 else 0.0

            rows.append({
                'project_id': project.id,
                'employee_id': emp_id,
                'selling_price_per_hour': unit_price,
                'cost_per_hour': unit_price,  # Cost per hour matches unit price
                'expected_hours': expected_h,
                'time_spent': time_spent,
                'selling_total': selling_total,
                'cost_incurred': cost_incurred,
                'profit': profit,
                'profit_margin': margin,
            })

        return rows


class ProjectProject(models.Model):
    _inherit = 'project.project'

    def _sync_resource_profit(self):
        # prevent re-entry across workers
        if self.env.context.get('_rpm_sync_in_progress'):
            return True

        ResourceProfit = self.env['project.resource.profit']

        # Run with recursion guard
        self = self.with_context(_rpm_sync_in_progress=True)

        for project in self:
            try:
                old = ResourceProfit.search([('project_id', '=', project.id)])
                if old:
                    old.unlink()  # SAFE (recordset unlink only)

                rows = ResourceProfit._calc_for_project(project)
                if rows:
                    for r in rows:
                        ResourceProfit.create(r)

            except Exception:
                _logger.exception("Failed to sync project.resource.profit for project %s", project.id)

        return True

    def action_open_resource_profitability(self):
        """Open resource profitability view for the selected project(s)"""
        # Force sync before showing data
        self._sync_resource_profit()

        return {
            'name': 'Resource Profitability',
            'type': 'ir.actions.act_window',
            'res_model': 'project.resource.profit',
            'view_mode': 'tree',
            'view_id': self.env.ref('lba_profitability_module.view_project_resource_profit_tree').id,
            'domain': [('project_id', 'in', self.ids)],
            'context': {'default_project_id': self.id},
        }

# -------------------------
# TRIGGERS: Task / Sale Order Line / Timesheet
# -------------------------
class ProjectTask(models.Model):
    _inherit = 'project.task'

    # When planned_hours changes (computed from start/deadline), we trigger sync.
    def write(self, vals):
        # capture old planned_hours for changed tasks before write
        old_planned = {t.id: float(t.planned_hours or 0.0) for t in self}
        res = super(ProjectTask, self).write(vals)
        # after write, detect tasks where planned_hours changed
        to_sync_projects = self.env['project.project']
        for t in self:
            old = old_planned.get(t.id, 0.0)
            new = float(t.planned_hours or 0.0)
            if abs(new - old) > 0.0001:
                if t.project_id:
                    to_sync_projects |= t.project_id
        if to_sync_projects:
            to_sync_projects._sync_resource_profit()
        return res


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    # Ensure we run sync when qty_delivered actually changes
    def write(self, vals):
        # capture old delivered qtys
        old_qty = {l.id: float(l.qty_delivered or 0.0) for l in self}
        res = super(SaleOrderLine, self).write(vals)
        # after write, compare and sync projects if changed
        to_sync_projects = self.env['project.project']
        for l in self:
            try:
                new_qty = float(l.qty_delivered or 0.0)
            except Exception:
                new_qty = 0.0
            old = old_qty.get(l.id, 0.0)
            if abs(new_qty - old) > 0.0001:
                # find related project(s)
                proj = False
                if l.order_id and getattr(l.order_id, 'project_id', False):
                    proj = l.order_id.project_id
                # also check tasks linked to line
                if not proj:
                    tasks = l.task_ids
                    if tasks:
                        proj = tasks[0].project_id
                if proj:
                    to_sync_projects |= proj
        if to_sync_projects:
            to_sync_projects._sync_resource_profit()
        return res


class AccountAnalyticLine(models.Model):
    _inherit = 'account.analytic.line'

    so_line = fields.Many2one(
        'sale.order.line',
        string="Sales Order Line",
        index=True,
        ondelete='set null'
    )

    @api.model_create_multi
    def create(self, vals_list):
        recs = super(AccountAnalyticLine, self).create(vals_list)
        projects = recs.mapped('project_id')
        if projects:
            projects._sync_resource_profit()
        return recs

    def write(self, vals):
        interesting = {'unit_amount', 'task_id', 'employee_id', 'sale_line_id'}
        perform = any(k in vals for k in interesting)
        res = super(AccountAnalyticLine, self).write(vals)
        if perform:
            projects = self.mapped('project_id')
            if projects:
                projects._sync_resource_profit()
        return res

