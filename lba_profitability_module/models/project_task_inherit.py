# -*- coding: utf-8 -*-
from odoo import models, fields, api
from datetime import date, timedelta
from odoo.exceptions import ValidationError   # <-- ADD THIS


class ProjectProject(models.Model):
    _inherit = 'project.project'

    sale_line_id = fields.Many2one(
        'sale.order.line',
        string='Sales Order Item',
        help="Sales order item from which this project originates."
    )

    sale_order_id = fields.Many2one(
        related='sale_line_id.order_id',
        string='Sales Order',
        store=True,
        readonly=True
    )


class ProjectTask(models.Model):
    _inherit = 'project.task'


    assigned_employee_ids = fields.Many2many(
        'hr.employee',
        string="Assigned Employees",
        help="Multiple employees can be assigned to this task"
    )

    sale_line_id = fields.Many2one(
        'sale.order.line',
        string='Sales Order Item',
        compute='_compute_sale_line_id',
        store=True,
        readonly=False,
        help="Sales order item linked through the project."
    )

    sale_order_id = fields.Many2one(
        'sale.order',
        string='Sales Order',
        compute='_compute_sale_line_id',
        store=True,
        readonly=False
    )

    job_rate_id = fields.Many2one(
        'project.job.rate',
        string="Task Job Rate",
        required=True,
        help="Job rate for this task - all assigned employees inherit this rate"
    )

    average_timesheet_hours = fields.Float(
        string="Average Timesheet Hours",
        compute="_compute_timesheet_totals",
        store=True
    )

    total_timesheet_hours = fields.Float(
        string="Average Timesheet Hours",
        compute="_compute_timesheet_totals",
        store=True
    )
    # just added today sale_line_id
    @api.depends('timesheet_ids.unit_amount', 'assigned_employee_ids', 'sale_line_id')
    def _compute_timesheet_totals(self):
        for task in self:
            timesheets = task.timesheet_ids
            if not task.job_rate_id or 'consultant' not in task.job_rate_id.name.lower():
                timesheets = timesheets.filtered(lambda ts: ts.employee_id in task.assigned_employee_ids)
            # timesheets = task.timesheet_ids.filtered(
            #     lambda ts: ts.employee_id in task.assigned_employee_ids
            # )
            total_hours = sum(timesheets.mapped('unit_amount'))
            employee_count = len(task.assigned_employee_ids) or 1
            task.total_timesheet_hours = total_hours
            task.average_timesheet_hours = total_hours / employee_count if employee_count > 0 else 0.0
            if task.sale_line_id:
                task.sale_line_id._compute_delivered_from_tasks()
                # just added today
                if task.project_id:
                    task.project_id._compute_profitability()

    @api.depends('project_id.sale_line_id')
    def _compute_sale_line_id(self):
        """
        Automatically link the Sales Order Line and Sales Order
        from the related Project.
        """
        for task in self:
            if task.project_id and task.project_id.sale_line_id:
                task.sale_line_id = task.project_id.sale_line_id
                task.sale_order_id = task.project_id.sale_order_id
            else:
                task.sale_line_id = False
                task.sale_order_id = False

    # planned_hours = fields.Float(string="Planned Hours", compute="_compute_planned_hours",
    #                              help="This is planned hours for project", store=True, track=True)
    # new adjustment on the field code above
    planned_hours = fields.Float(
        string="Planned Hours",
        compute="_compute_planned_hours",
        store=True,
        track=True,
        help="Automatically synced from the Sales Order Line quantity"
    )

    task_starting_date = fields.Date(string="Task Starting Date")


    # new adjustment on the above function
    @api.depends('sale_line_id.product_uom_qty')
    def _compute_planned_hours(self):
        for task in self:
            if task.sale_line_id:
                task.planned_hours = task.sale_line_id.product_uom_qty or 0.0
            else:
                task.planned_hours = 0.0

    @api.constrains('task_starting_date', 'date_deadline', 'planned_hours')
    def _check_task_duration_vs_planned(self):
        for task in self:
            if not task.task_starting_date or not task.date_deadline or task.planned_hours <= 0:
                continue

            calendar = (
                    task.project_id.company_id.resource_calendar_id
                    or task.company_id.resource_calendar_id
            )

            if not calendar:
                continue

            start_dt = fields.Datetime.to_datetime(task.task_starting_date)
            end_dt = fields.Datetime.to_datetime(task.date_deadline) + timedelta(days=1, seconds=-1)

            if start_dt >= end_dt:
                continue

            working_hours = calendar.get_work_hours_count(
                start_dt,
                end_dt,
                compute_leaves=True
            )

            if working_hours > task.planned_hours:
                raise ValidationError(
                    f"Task duration ({working_hours:.2f} hrs) exceeds Planned Duration "
                    f"({task.planned_hours:.2f} hrs). Reduce the task time window."
                )

    @api.constrains('task_starting_date', 'date_deadline')
    def _check_start_date_vs_deadline(self):
        """Validate that starting date is before deadline"""
        for task in self:
            if task.task_starting_date and task.date_deadline:
                start_date = fields.Date.to_string(task.task_starting_date) if isinstance(task.task_starting_date,
                                                                                          date) else task.task_starting_date
                deadline = fields.Date.to_string(task.date_deadline) if isinstance(task.date_deadline,
                                                                                   date) else task.date_deadline

                if task.task_starting_date > task.date_deadline:
                    raise ValidationError(
                        "❌ Invalid dates!\n"
                        f"Task starting date ({start_date}) cannot be later than or equal to the deadline ({deadline}).\n"
                        "Please set a starting date that comes before the deadline."
                    )