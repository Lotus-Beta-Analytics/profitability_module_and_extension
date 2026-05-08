# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api
from odoo.osv import expression
from odoo.exceptions import ValidationError, UserError
from odoo.tools.translate import _
from datetime import date, timedelta
_logger = logging.getLogger(__name__)



class ProjectEnhancement(models.Model):
    _inherit = 'project.project'

    name = fields.Char('Name', required=True)
    pmo = fields.Many2one(
        'hr.employee', string='PMO',
        default=lambda self: self._get_pmo()
    )
    display_planning_timesheet_analysis = fields.Boolean(
        string="Display Planning Timesheet Analysis",
        default=False
    )
    avg_employee_profitability = fields.Float(
        string="Average Employee Profitability (%)",
        compute="_compute_employee_profitability_score",
        store=False,
    )
    allocated_hours = fields.Float(string="Allocated Hours", compute="_compute_allocated_hours", store=True, tracking=True)

    project_progress = fields.Float(
        string="Project Progress (%)",
        compute='_compute_project_progress',
        store=True,
        groups="project.group_project_manager",
        digits=(16, 2)
    )

    # total_project = fields.Integer(string="Total active Projects", compute="_compute_total_project")

    @api.depends('task_ids.progress')
    def _compute_project_progress(self):
        """Calculates the project's overall progress by averaging the progress of all associated tasks."""
        for project in self:
            # Filter for tasks that have a progress value to be included in the average.
            # You might adjust this filter based on task stages you want to exclude (e.g., cancelled).
            tasks = project.task_ids.filtered(lambda t: t.progress > 0.0 or t.stage_id.fold is False)

            if tasks:
                # Calculate the simple average of all task progress percentages
                total_progress = sum(tasks.mapped('progress'))
                project.project_progress = total_progress / len(tasks)
            else:
                project.project_progress = 0.0

    @api.depends('date_start', 'date')  # <-- CORRECTED: Now depends on 'date_start' and 'date'
    def _compute_allocated_hours(self):
        """Calculates the total working hours between the project's start and end dates."""
        for project in self:
            allocated_hours = 0.0

            # Use the correct, existing fields confirmed in the XML view
            if project.date_start and project.date:
                calendar = project.company_id.resource_calendar_id

                # 1. Convert Date fields to Datetime objects
                start_dt = fields.Datetime.to_datetime(project.date_start)

                # 2. CRUCIAL FIX: Adjust the end date to the last second of the day
                #    to ensure the entire planned end day's working hours are included.
                #    If you use project.date (midnight), it excludes the last day.
                end_dt = fields.Datetime.to_datetime(project.date) + timedelta(days=1, seconds=-1)

                # 3. Compute actual working hours using the resource calendar
                if calendar:
                    allocated_hours = calendar.get_work_hours_count(
                        start_dt,
                        end_dt,
                        compute_leaves=True  # Respects public holidays and leaves
                    )

            project.allocated_hours = allocated_hours


# You may also want to update your date constraint to use the correct fields:
    @api.constrains('date_start', 'date')
    def _check_dates(self):
        for rec in self:
            if rec.date_start and rec.date and rec.date_start > rec.date:
                raise ValidationError("End Date must be after Start Date.")

    # This is what I have

    starting_date = fields.Date(string="Starting Date")
    ending_date = fields.Date(string="Ending Date")

    department_id = fields.Many2one('hr.department', string='Department')
    department_manager_id = fields.Many2one(
        'hr.employee', string='Department Manager',
        domain="[('department_id', '=', department_id)]",
        compute="_compute_department_manager", store=True, readonly=True
    )
    team_lead_id = fields.Many2one(
        'hr.employee', string='Team Lead',
        domain="[('department_id', '=', department_id)]"
    )
    project_manager = fields.Many2one(
        'hr.employee', string='Project Manager',
        domain="[('department_id', '=', 7)]"
    )

    status = fields.Selection([
        ('active', 'Active'),
        ('on_hold', 'On Hold'),
        ('deprioritized', 'De-prioritized'),
        ('closed', 'Closed'),
    ], default='active', required=True)

    current_user_id = fields.Many2one(
        'res.users', compute="_compute_current_user", store=False
    )

    # Budget Fields
    # currency_id = fields.Many2one('res.currency', related='company_id.currency_id', store=True)
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        default=lambda self: self.env.company.currency_id.id,
        readonly=True  # Or set based on project configuration
    )
    # currency_symbol = fields.Char(related='currency_id.symbol')

    budget = fields.Monetary(
        string='Budget',
        compute='_compute_budget_from_so',
        store=True,
        readonly=False,
        tracking=True,
        help="Automatically set from the total amount of the confirmed "
             "Sales Order linked to this project.",
    )
    budget_utilized = fields.Monetary(string='Budget Utilized', compute='_compute_budget_utilized', store=True)
    budget_remaining = fields.Monetary(string='Remaining Budget', compute='_compute_budget_remaining', store=True)
    profitability = fields.Monetary(string='Profitability', compute='_compute_profitability', store=True)
    forecasted_budget_overrun = fields.Monetary(string='Forecasted Budget Overrun', compute='_compute_forecasted_overrun', store=True)
    budget_alert_threshold = fields.Float(string="Budget Alert Threshold (%)", default=80.0)
    budget_alert_sent = fields.Boolean(string='Budget Alert Sent', default=False)
    budget_utilization = fields.Float(
        string='Budget Utilization (%)',
        compute='_compute_budget_utilization',
        store=True,
        help="How much of the total budget has been spent, as a percentage."
    )

    budget_status = fields.Selection(
        [
            ('safe', 'Safe'),
            ('warning', 'Approaching Limit'),
            ('exceeded', 'Exceeded'),
        ],
        string='Budget Status',
        compute='_compute_budget_utilization',
        store=True,
        help="Visual indicator for how the project is tracking against its budget."
    )


    # new modification today monday 17th of nov
    @api.model
    def create(self, vals):
        project = super().create(vals)

        # This will ONLY trigger when project is auto-created from a Sales Order
        if project.sale_order_id:
            so = project.sale_order_id

            # 1. Use custom title if user typed one
            if so.project_title and so.project_title.strip():
                base = so.project_title.strip()
            else:
                # 2. Fallback to SO number + client name
                client = so.partner_id.name or ""
                base = so.name + (f" - {client}" if client else "")

            # 3. Generate PROJ/2025/001, PROJ/2025/002, etc.
            proj_code = self.env['ir.sequence'].next_by_code('project.auto.code') or 'PROJ/2025/001'

            # Final name
            project.name = f"{base} / {proj_code}"

            # Keep analytic account clean too
            if project.analytic_account_id:
                project.analytic_account_id.name = project.name

        return project



    @api.depends('budget', 'budget_utilized', 'budget_alert_threshold')
    def _compute_budget_utilization(self):
        for project in self:
            if project.budget:
                utilization = (project.budget_utilized / project.budget) * 100
                project.budget_utilization = utilization

                if utilization >= project.budget_alert_threshold:
                    project.budget_status = 'exceeded'
                elif utilization >= (project.budget_alert_threshold * 0.8):
                    project.budget_status = 'warning'
                else:
                    project.budget_status = 'safe'
            else:
                project.budget_utilization = 0.0
                project.budget_status = 'safe'
    # Logs & Relations
    change_log_ids = fields.One2many('project.change.log', 'project_id', string="Change Logs", readonly=True)
    task_ids = fields.One2many('project.task', 'project_id', string='Tasks')
    task_names = fields.Char(string="Task Names", compute="_compute_task_names", store=True)
    expense_ids = fields.One2many('hr.expense', 'project_id', readonly=True, store=True)
    activity_ids = fields.One2many('mail.activity', 'res_id', domain=lambda self: [('res_model', '=', self._name)], string='Activities', auto_join=True)
    is_edit_mode = fields.Boolean(default=False)

    # Role Statuses
    project_manager_status = fields.Selection([
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ], string='Project Manager Status')

    team_lead_status = fields.Selection([
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ], string='Team Lead Status')

    department_manager_status = fields.Selection([
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ], string='Department Manager Status')

    # Role Acceptance Buttons Visibility
    can_accept_team_lead = fields.Boolean(compute='_check_user_role')
    can_accept_project_manager = fields.Boolean(compute='_check_user_role')
    can_accept_department_manager = fields.Boolean(compute='_check_user_role')

    # ==============================
    # COMPUTES, CONSTRAINTS & ONCHANGE
    # ==============================
    
    can_edit_project_manager = fields.Boolean(string='Can Edit Project Manager', compute='_compute_role_edit_rights')
    can_edit_team_lead = fields.Boolean(string='Can Edit Team Lead', compute='_compute_role_edit_rights')
    can_edit_department_manager = fields.Boolean(string='Can Edit Department Manager', compute='_compute_role_edit_rights')
    can_edit_pmo = fields.Boolean(string='Can Edit PMO', compute='_compute_role_edit_rights')

    @api.depends_context('uid')
    def _compute_role_edit_rights(self):
        user = self.env.user

        is_pm = user.has_group('lba_profitability_module.group_project_manager')
        is_team_lead = user.has_group('lba_profitability_module.group_team_lead')
        is_dept_manager = user.has_group('lba_profitability_module.group_department_manager')
        is_pmo = user.has_group('lba_profitability_module.group_pmo')

        for project in self:
            project.can_edit_pmo = is_pmo

            project.can_edit_project_manager = (
                is_pm and
                project.project_manager and
                project.project_manager.user_id.id == user.id and
                project.project_manager_status == 'accepted'
            )

            project.can_edit_department_manager = (
                is_dept_manager and
                project.department_manager_id and
                project.department_manager_id.user_id.id == user.id and
                project.department_manager_status == 'accepted'
            )

            project.can_edit_team_lead = (
                is_team_lead and
                project.team_lead_id and
                project.team_lead_id.user_id.id == user.id and
                project.team_lead_status == 'accepted'
            )
            
    @api.depends_context('uid')
    def _compute_current_user(self):
        for rec in self:
            rec.current_user_id = self.env.user

    @api.depends('department_id')
    def _compute_department_manager(self):
        for rec in self:
            rec.department_manager_id = rec.department_id.manager_id if rec.department_id else False

    @api.constrains('starting_date', 'ending_date')
    def _check_dates(self):
        for rec in self:
            if rec.starting_date and rec.ending_date and rec.starting_date > rec.ending_date:
                raise ValidationError("End Date must be after Start Date.")

    # @api.depends('project_manager_status', 'team_lead_status', 'department_manager_status', 'current_user_id')
    # def _check_user_role(self):
    #     for rec in self:
    #         user = rec.current_user_id
    #         rec.can_accept_project_manager = rec.project_manager_status == 'pending' and rec.project_manager.user_id == user
    #         rec.can_accept_team_lead = rec.team_lead_status == 'pending' and rec.team_lead_id.user_id == user
    #         rec.can_accept_department_manager = rec.department_manager_status == 'pending' and rec.department_manager_id.user_id == user
    # just added today
    @api.depends(
        'project_manager_status',
        'team_lead_status',
        'department_manager_status',
        'current_user_id',
        'project_manager.user_id',
        'team_lead_id.user_id',
        'department_manager_id.user_id',
    )
    def _check_user_role(self):
        for rec in self:
            user = rec.current_user_id

            rec.can_accept_project_manager = (
                    rec.project_manager_status == 'pending'
                    and rec.project_manager
                    and rec.project_manager.user_id == user
            )

            rec.can_accept_team_lead = (
                    rec.team_lead_status == 'pending'
                    and rec.team_lead_id
                    and rec.team_lead_id.user_id == user
            )

            rec.can_accept_department_manager = (
                    rec.department_manager_status == 'pending'
                    and rec.department_manager_id
                    and rec.department_manager_id.user_id == user
            )
    # just added today by adding only 'task_ids'
    @api.depends('task_ids', 'task_ids.name')
    def _compute_task_names(self):
        for rec in self:
            rec.task_names = ', '.join(rec.task_ids.mapped('name'))
            
    #setting status of user's roles
    def _update_status_fields(self):
        for record in self:
            if record.project_manager and not record.project_manager_status:
                record.project_manager_status = 'pending'

            if record.team_lead_id and not record.team_lead_status:
                record.team_lead_status = 'pending'

            if record.department_manager_id and not record.department_manager_status:
                record.department_manager_status = 'pending'

            if not record.name:
                raise UserError(_("Name field cannot be empty!"))
            
    decline_reason = fields.Text('Decline Reason', help="Reason for declining the role.")
    
    @api.onchange('project_manager')
    def _onchange_project_manager(self):
        if self.project_manager:
            manager_name = self.project_manager.sudo().name
            return {
                'warning': {
                    'title': "Confirm Assignment",
                    'message': f"Are you sure you want to assign {manager_name} as Project Manager?",
                }
            }

    @api.onchange('team_lead_id')
    def _onchange_team_lead(self):
        if self.team_lead_id:
            return {
                'warning': {
                    'title': "Confirm Assignment",
                    'message': f"Are you sure you want to assign {self.team_lead_id.name} as Team Lead?",
                }
            }

    @api.onchange('department_manager_id')
    def _onchange_department_manager(self):
        if self.department_manager_id:
            return {
                'warning': {
                    'title': "Confirm Assignment",
                    'message': f"Are you sure you want to assign {self.department_manager_id.name} as Department Manager?",
                }
            }

    total_hours = fields.Float(string="Total Expected Hours", compute="_compute_profitability", store=True)
    total_revenue = fields.Float(string="Total Selling Price", compute="_compute_profitability", store=True)
    total_cost = fields.Float(string="Total Internal Cost Price", compute="_compute_profitability", store=True)
    profit = fields.Float(string="Profit", compute="_compute_profitability", store=True)
    profit_margin = fields.Float(string="Profit Margin (%)", compute="_compute_profitability", store=True)
    total_profit = fields.Float(string="Total Profit", compute="_compute_profitability", store=True)
    # total_expenses = fields.Float(string="Other Expenses", compute="_compute_profitability", store=True)
    total_expenses = fields.Float(string="Other Expenses", compute="_compute_total_expenses", store=True)
    resource_profit_ids = fields.One2many(
        'project.resource.profit', 'project_id',
        string='Per-resource Profitability', copy=False
    )


    # SIMPLE: Total Project Cost = Internal Cost + Other Expenses
    total_project_cost = fields.Monetary(
        string="Total Project Cost",
        compute="_compute_total_project_cost",
        store=True,
        currency_field='currency_id'
    )

    @api.depends('total_cost', 'total_expenses')
    def _compute_total_project_cost(self):
        for project in self:
            project.total_project_cost = (project.total_cost or 0.0) + (project.total_expenses or 0.0)


    @api.depends('analytic_account_id.line_ids.amount', 'expense_ids.total_amount', 'expense_ids.state')
    def _compute_total_expenses(self):
        Expense = self.env['hr.expense']
        for project in self:
            total_expenses = 0.0
            if project.analytic_account_id:
                expense_lines = project.analytic_account_id.line_ids.filtered(
                    lambda l: l.amount < 0
                )
                analytic_expenses = abs(sum(expense_lines.mapped('amount')))
                total_expenses += analytic_expenses

            direct_expenses = Expense.search([
                ('project_id', '=', project.id),
                ('state', '=', 'approved'),
            ])
            hr_expenses = sum(direct_expenses.mapped('total_amount') or [])
            total_expenses += hr_expenses

            project.total_expenses = total_expenses


    def action_open_resource_profitability(self):
        """Open resource profitability for this project"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Resource Profitability - {self.name}',
            'res_model': 'project.resource.profit',
            'view_mode': 'tree',
            'domain': [('project_id', '=', self.id)],
            'context': {
                'search_default_project_id': self.id,
                'default_project_id': self.id
            },
            'target': 'current'
        }

    def action_refresh_resource_profit(self):
        """Recompute and store per-resource profit rows for this project."""
        ResourceProfit = self.env['project.resource.profit']
        for project in self:
            # Remove old rows
            old = ResourceProfit.search([('project_id', '=', project.id)])
            if old:
                old.unlink()
            # Generate new rows
            rows = ResourceProfit._calc_for_project(project)
            if rows:
                ResourceProfit.create(rows)
        return True

    # ==============================
    # ROLE ACCEPT / DECLINE
    # ==============================

    def accept_role(self, role):
        for rec in self:
            if role == 'project_manager':
                rec.project_manager_status = 'accepted'
            elif role == 'team_lead':
                rec.team_lead_status = 'accepted'
            elif role == 'department_manager':
                rec.department_manager_status = 'accepted'
            rec._send_role_acceptance_email(role)

    def decline_role(self, role, reason):
        if not reason:
            raise ValidationError("You must provide a reason for declining the role.")

        for rec in self:
            assigner = rec.write_uid or self.env.user
            notification_msg = f"{role.replace('_', ' ').title()} role for {rec.name} has been declined. Reason: {reason}"
            rec.message_notify(body=notification_msg, partner_ids=[assigner.partner_id.id])
            rec._send_role_decline_email(role, reason)

            if role == 'project_manager':
                rec.project_manager_status = 'declined'
                rec.project_manager = False
            elif role == 'team_lead':
                rec.team_lead_status = 'declined'
                rec.team_lead_id = False
            elif role == 'department_manager':
                rec.department_manager_status = 'declined'
                rec.department_manager_id = False

    # ==============================
    # UTILITIES
    # ==============================

    def _get_pmo(self):
        department = self.env['hr.department'].sudo().browse(7)
        return department.manager_id.id if department and department.manager_id else False

    # def _send_role_acceptance_email(self, role):
    #     for rec in self:
    #         assigner = rec.write_uid
    #         employee = self.env['hr.employee'].search([('user_id', '=', assigner.id)], limit=1)
    #
    #         if not employee or not employee.work_email:
    #             continue
    #
    #         subject = f"{role.replace('_', ' ').title()} role for '{rec.name}' has been accepted."
    #         body = f"<p>The <strong>{role.replace('_', ' ').title()}</strong> role for project <strong>{rec.name}</strong> has been accepted.</p>"
    #
    #         rec._notify_user(employee, subject, body)
    def _send_role_acceptance_email(self, role):
        for rec in self:

            assigner = rec.write_uid.sudo()

            employee = self.env['hr.employee'].sudo().search(
                [('user_id', '=', assigner.id)],
                limit=1
            )

            if not employee or not employee.work_email:
                continue

            subject = f"{role.replace('_', ' ').title()} role for '{rec.name}' has been accepted."

            body = f"""
            <p>
                The <strong>{role.replace('_', ' ').title()}</strong> role
                for project <strong>{rec.name}</strong> has been accepted.
            </p>
            """

            rec.sudo()._notify_user(employee.sudo(), subject, body)

    # def _send_role_decline_email(self, role, reason):
    #     """Helper function to send a role decline email to assigner."""
    #     for project in self:
    #         assigner = project.write_uid or self.env.user
    #         subject = f"{role.replace('_', ' ').title()} Role Declined"
    #         body_html = f"""
    #             <p>Hello,</p>
    #             <p>The <strong>{role.replace('_', ' ').title()}</strong> role for project <strong>{project.name}</strong> has been declined.</p>
    #             <p><strong>Reason:</strong> {reason}</p>
    #         """
    #
    #         if assigner and assigner.partner_id.email:
    #             project.message_post(
    #                 body=body_html,
    #                 subject=subject,
    #                 partner_ids=[assigner.partner_id.id],
    #                 subtype_xmlid='mail.mt_comment',
    #             )

            #rec._notify_user(employee, subject, body)
    def _send_role_decline_email(self, role, reason):
        """Helper function to send a role decline email to assigner."""
        for project in self:

            assigner = (project.write_uid or self.env.user).sudo()

            subject = f"{role.replace('_', ' ').title()} Role Declined"

            body_html = f"""
                <p>Hello,</p>
                <p>The <strong>{role.replace('_', ' ').title()}</strong> role for project <strong>{project.name}</strong> has been declined.</p>
                <p><strong>Reason:</strong> {reason}</p>
            """

            if assigner and assigner.partner_id and assigner.partner_id.email:
                project.sudo().message_post(
                    body=body_html,
                    subject=subject,
                    partner_ids=[assigner.partner_id.id],
                    subtype_xmlid='mail.mt_comment',
                )

    # def _notify_user(self, employee, subject, body_html):
    #     self.ensure_one()
    #     partner = employee.user_id.partner_id
    #
    #     if partner and partner.id not in self.message_partner_ids.ids:
    #         self.message_subscribe(partner_ids=[partner.id])
    #
    #     self.message_post(
    #         body=body_html,
    #         subject=subject,
    #         message_type='notification',
    #         subtype_xmlid='mail.mt_comment',
    #         partner_ids=[partner.id],
    #     )
    #
    #     self.env['mail.mail'].sudo().create({
    #         'subject': subject,
    #         'body_html': body_html,
    #         'email_to': employee.work_email,
    #     }).send()
    #
    #     activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
    #     model = self.env['ir.model'].sudo().search([('model', '=', 'project.project')], limit=1)
    #
    #     if activity_type and model:
    #         self.env['mail.activity'].sudo().create({
    #             'res_model_id': model.id,
    #             'res_id': self.id,
    #             'activity_type_id': activity_type.id,
    #             'summary': subject,
    #             'note': body_html,
    #             'user_id': employee.user_id.id,
    #         })

    def _notify_user(self, employee, subject, body_html):

        self.ensure_one()

        employee = employee.sudo()

        partner = employee.user_id.sudo().partner_id

        if partner and partner.id not in self.message_partner_ids.ids:
            self.sudo().message_subscribe(partner_ids=[partner.id])

        self.sudo().message_post(
            body=body_html,
            subject=subject,
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
            partner_ids=[partner.id],
        )

        if employee.work_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body_html,
                'email_to': employee.work_email,
            }).send()

        activity_type = self.env.ref(
            'mail.mail_activity_data_todo',
            raise_if_not_found=False
        )

        model = self.env['ir.model'].sudo().search(
            [('model', '=', 'project.project')],
            limit=1
        )

        if activity_type and model and employee.user_id:
            self.env['mail.activity'].sudo().create({
                'res_model_id': model.id,
                'res_id': self.id,
                'activity_type_id': activity_type.id,
                'summary': subject,
                'note': body_html,
                'user_id': employee.user_id.id,
            })

    def accept_team_lead(self):
        self.accept_role('team_lead')

    def decline_team_lead(self):
        reason = self.decline_reason or 'No reason provided'
        self.decline_role('team_lead', reason)

    def accept_project_manager(self):
        self.accept_role('project_manager')

    def decline_project_manager(self):
        reason = self.decline_reason or 'No reason provided'
        self.decline_role('project_manager', reason)

    def accept_department_manager(self):
        self.accept_role('department_manager')

    def decline_department_manager(self):
        reason = self.decline_reason or 'No reason provided'
        self.decline_role('department_manager', reason)

    @api.depends('department_id')
    def _compute_department_manager(self):
        """Update the Department Manager and clear Team Lead when the department changes."""
        for record in self:
            if record.department_id:
                record.department_manager_id = record.department_id.manager_id
                record.team_lead_id = False
            else:
                record.department_manager_id = False
                record.team_lead_id = False

    @api.depends('task_ids.name')
    def _compute_task_names(self):
        for project in self:
            project.task_names = ', '.join(project.task_ids.mapped('name'))

    def _get_base_url(self):
        return self.env['ir.config_parameter'].sudo().get_param('web.base.url').rstrip('/')

    #
    # implementation modified by me as it gives:
    # everything spent on the project
    # the total reflects everything spent on the project
    @api.depends('task_ids.timesheet_ids.unit_amount', 'task_ids.timesheet_ids.employee_id', 'expense_ids.total_amount')
    def _compute_budget_utilized(self):
        for project in self:
            total_time_cost = 0.0
            total_expense_cost = 0.0

            # Sum of all timesheet costs (cumulative)
            for task in project.task_ids:
                for ts in task.timesheet_ids:
                    employee_cost = ts.employee_id.timesheet_cost or 0.0  # Ensure defined
                    total_time_cost += ts.unit_amount * employee_cost  # unit_amount = hours

            # Sum of all project-linked expenses
            for exp in project.expense_ids:
                total_expense_cost += exp.total_amount

            # Total utilized
            project.budget_utilized = total_time_cost + total_expense_cost


        profitability = fields.Float(
            string="Forecasted Profitability",
            compute='_compute_profitability',
            store=True,
            groups="project.group_project_manager",
            digits=(16, 2)
        )


    # correlation of project financial profitability with employee's profitability score
    @api.depends('task_ids.timesheet_ids')
    def _compute_employee_profitability_score(self):
        for project in self:
            total_score = 0.0
            total_employees = set()

            for task in project.task_ids:
                for ts in task.timesheet_ids:
                    if ts.employee_id:
                        total_score += ts.employee_id.profitability_score or 0.0
                        total_employees.add(ts.employee_id.id)

            project.avg_employee_profitability = total_score / len(total_employees) if total_employees else 0.0

    # def _send_role_assignment_email(self, project, role):
    #     employee = None
    #     subject = ''
    #     body_html = ''
    #     assigned_by = project.write_uid or self.env.user
    #
    #     if role == 'project_manager' and project.project_manager:
    #         employee = project.project_manager
    #         subject = f"You have been assigned as Project Manager for the project: {project.name}"
    #     elif role == 'team_lead' and project.team_lead_id:
    #         employee = project.team_lead_id
    #         subject = f"You have been assigned as Team Lead for the project: {project.name}"
    #     elif role == 'department_manager' and project.department_manager_id:
    #         employee = project.department_manager_id
    #         subject = f"You have been assigned as Department Manager for the project: {project.name}"
    #
    #     if not employee or not employee.user_id or not employee.user_id.partner_id:
    #         return
    #
    #     action_url = f"{self._get_base_url()}/web#id={project.id}&model=project.project&view_type=form"
    #     body_html = (
    #         f"<p>Dear {employee.name},</p>"
    #         f"<p>You have been assigned as <b>{role.replace('_', ' ').title()}</b> for the project: <strong>{project.name}</strong>.</p>"
    #         f"<p>This role has been assigned by {assigned_by.name}.</p>"
    #         f"<p><a href='{action_url}'>Accept/Decline Role</a></p>"
    #     )
    #
    #     if employee.work_email:
    #         self.env['mail.mail'].sudo().create({
    #             'subject': subject,
    #             'body_html': body_html,
    #             'email_to': employee.work_email,
    #         }).send()
    #
    #     partner_id = employee.user_id.partner_id.id
    #     if partner_id not in project.message_partner_ids.ids:
    #         project.message_subscribe(partner_ids=[partner_id])
    #
    #     project.message_post(
    #         body=body_html,
    #         subject=subject,
    #         message_type='notification',
    #         subtype_xmlid="mail.mt_comment",
    #         partner_ids=[partner_id],
    #     )
    #
    #     model = self.env['ir.model'].sudo().search([('model', '=', 'project.project')], limit=1)
    #     activity_type = self.env.ref('mail.mail_activity_data_todo')
    #
    #     if model and activity_type:
    #         self.env['mail.activity'].sudo().create({
    #             'res_model_id': model.id,
    #             'res_id': project.id,
    #             'activity_type_id': activity_type.id,
    #             'summary': subject,
    #             'note': body_html,
    #             'user_id': employee.user_id.id,
    #         })

    def _send_role_assignment_email(self, project, role):

        project = project.sudo()

        employee = None
        subject = ''
        assigned_by = (project.write_uid or self.env.user).sudo()

        if role == 'project_manager' and project.project_manager:
            employee = project.project_manager.sudo()
            subject = f"You have been assigned as Project Manager for the project: {project.name}"

        elif role == 'team_lead' and project.team_lead_id:
            employee = project.team_lead_id.sudo()
            subject = f"You have been assigned as Team Lead for the project: {project.name}"

        elif role == 'department_manager' and project.department_manager_id:
            employee = project.department_manager_id.sudo()
            subject = f"You have been assigned as Department Manager for the project: {project.name}"

        if not employee or not employee.user_id or not employee.user_id.partner_id:
            return

        action_url = f"{self._get_base_url()}/web#id={project.id}&model=project.project&view_type=form"

        body_html = (
            f"<p>Dear {employee.name},</p>"
            f"<p>You have been assigned as <b>{role.replace('_', ' ').title()}</b> for the project: <strong>{project.name}</strong>.</p>"
            f"<p>This role has been assigned by {assigned_by.name}.</p>"
            f"<p><a href='{action_url}'>Accept/Decline Role</a></p>"
        )

        if employee.work_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body_html,
                'email_to': employee.work_email,
            }).send()

        partner_id = employee.user_id.partner_id.id

        if partner_id not in project.message_partner_ids.ids:
            project.sudo().message_subscribe(partner_ids=[partner_id])

        project.sudo().message_post(
            body=body_html,
            subject=subject,
            message_type='notification',
            subtype_xmlid="mail.mt_comment",
            partner_ids=[partner_id],
        )

        model = self.env['ir.model'].sudo().search(
            [('model', '=', 'project.project')],
            limit=1
        )

        activity_type = self.env.ref(
            'mail.mail_activity_data_todo',
            raise_if_not_found=False
        )

        if model and activity_type and employee.user_id:
            self.env['mail.activity'].sudo().create({
                'res_model_id': model.id,
                'res_id': project.id,
                'activity_type_id': activity_type.id,
                'summary': subject,
                'note': body_html,
                'user_id': employee.user_id.id,
            })

    def _send_project_creation_email(self, project):
        pmo = project.pmo
        if not pmo or not pmo.user_id or not pmo.user_id.partner_id:
            return

        user_name = project.create_uid.name or "System"
        project_link = f"{self._get_base_url()}/web#id={project.id}&model=project.project&view_type=form"

        subject = f"New Project Onboarded: {project.name}"

        if project.document_upload_link:
            document_link_section = (
                f"<p><strong>📎 Kindly visit this link to see and upload documents pertaining to this project:</strong></p>"
                f"<p><a href='{project.document_upload_link}' style='background-color: #0078D4; color: white; padding: 10px 20px; "
                f"text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold; margin: 10px 0;'>"
                f"📁 Open Microsoft Teams Channel</a></p>"
                f"<p><small>Link: {project.document_upload_link}</small></p>"
            )
        else:
            document_link_section = (
                f"<p style='color: #ff6b6b; padding: 10px; background-color: #fff3cd; border-radius: 5px;'>"
                f"<strong>⚠️ Note:</strong> No Teams channel link has been provided for document sharing. "
                f"Please add a Teams link to the project or contact the sales team.</p>"
            )

        body_html = (
            f"<p>Dear {pmo.name},</p>"
            f"<p>A new project has been onboarded: <strong>{project.name}</strong>.</p>"
            f"<p>The project was created by {user_name} from Sales Order: {project.sale_order_id.name if project.sale_order_id else 'N/A'}. "
            f"This project requires your attention.</p>"
            f"<hr style='margin: 20px 0;'>"
            f"<p>Access the project details here: <a href='{project_link}'>View Project in Odoo</a></p>"
            f"<hr style='margin: 20px 0;'>"
            f"{document_link_section}"
        )

        if pmo.work_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body_html,
                'email_to': pmo.work_email,
            }).send()

        partner_id = pmo.user_id.partner_id.id
        if partner_id not in project.message_partner_ids.ids:
            project.message_subscribe(partner_ids=[partner_id])

        project.message_post(
            body=body_html,
            subject=subject,
            message_type='notification',
            subtype_xmlid="mail.mt_comment",
            partner_ids=[partner_id],
        )

        res_model_id = self.env['ir.model'].sudo().search([('model', '=', 'project.project')], limit=1).id
        activity_type_id = self.env.ref('mail.mail_activity_data_todo').id

        # Create activity with document link if available
        activity_note = f"New project '{project.name}' has been created and requires your attention."
        if project.document_upload_link:
            activity_note += f"\n\nTeams channel for document upload: {project.document_upload_link}"
        else:
            activity_note += f"\n\n⚠️ No Teams channel link provided. Please request the document sharing link from sales."

        self.env['mail.activity'].sudo().create({
            'res_model_id': res_model_id,
            'res_id': project.id,
            'activity_type_id': activity_type_id,
            'summary': f"Review new project: {project.name}",
            'note': activity_note,
            'user_id': pmo.user_id.id,
        })


    @api.depends('budget', 'budget_utilized')
    def _compute_budget_remaining(self):
        for project in self:
            project.budget_remaining = project.budget - project.budget_utilized

    @api.depends('budget_utilized')
    def _compute_forecasted_overrun(self):
        for project in self:
            project.forecasted_budget_overrun = max(project.budget_utilized - project.budget, 0.0)

    def _check_budget_alert(self):
        for project in self:
            if project.budget and project.budget_utilized / project.budget * 100 >= project.budget_alert_threshold and not project.budget_alert_sent:
                self._send_budget_alert(project)

    def _send_budget_alert(self, project):
        pmo = project.pmo
        if not pmo or not pmo.user_id or not pmo.user_id.partner_id:
            return

        subject = f"Budget Alert: {project.name} has exceeded the threshold"
        project_link = f"{self._get_base_url()}/web#id={project.id}&model=project.project&view_type=form"
        body_html = (
            f"<p>Dear {pmo.name},</p>"
            f"<p>The project <strong>{project.name}</strong> has exceeded the configured budget alert threshold of <strong>{project.budget_alert_threshold}%</strong>.</p>"
            f"<p><a href='{project_link}'>View Project</a></p>"
        )

        if pmo.work_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body_html,
                'email_to': pmo.work_email,
            }).send()

        partner_id = pmo.user_id.partner_id.id
        if partner_id not in project.message_partner_ids.ids:
            project.message_subscribe(partner_ids=[partner_id])

        project.message_post(
            body=body_html,
            subject=subject,
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
            partner_ids=[partner_id],
        )

        res_model_id = self.env['ir.model'].sudo().search([('model', '=', 'project.project')], limit=1).id
        activity_type_id = self.env.ref('mail.mail_activity_data_todo').id

        self.env['mail.activity'].sudo().create({
            'res_model_id': res_model_id,
            'res_id': project.id,
            'activity_type_id': activity_type_id,
            'summary': subject,
            'note': body_html,
            'user_id': pmo.user_id.id,
        })

    # this is updated midnight 29th of jan

    document_upload_link = fields.Char(
        string='Document Upload Link (Teams)',
        help="Microsoft Teams channel link for document sharing (copied from Sales Order)",
        copy=False
    )

    @api.model
    def create(self, vals):
        """Create project with PMO assignment, role logging, and notifications."""

        vals.setdefault('pmo', self._get_pmo())

        if 'department_id' in vals:
            department = self.env['hr.department'].browse(vals['department_id'])
            vals['department_manager_id'] = department.manager_id.id if department.manager_id else False

        project = super().create(vals)

        if project.sale_order_id and project.sale_order_id.project_document_link:
            project.document_upload_link = project.sale_order_id.project_document_link
            _logger.info(f"Synced Teams link from SO {project.sale_order_id.name} to new Project {project.name}")

        # Set initial role statuses
        role_status_map = {
            'project_manager': 'project_manager_status',
            'team_lead_id': 'team_lead_status',
            'department_manager_id': 'department_manager_status',
        }
        for role_field, status_field in role_status_map.items():
            if vals.get(role_field) and not getattr(project, status_field):
                setattr(project, status_field, 'pending')

        # Log project creation
        self.env['project.change.log'].sudo().create({
            'project_id': project.id,
            'field_name': 'Project Creation',
            'old_value': '',
            'new_value': f"Project '{project.name}' was created",
            'user_id': self.env.uid,
            'name': f"Change Log: Project Created - {project.name}",
            'change_date': fields.Datetime.now(),
        })

        # Log initial role assignments
        for role_field in role_status_map.keys():
            if vals.get(role_field):
                employee = self.env['hr.employee'].browse(vals[role_field])
                if employee.exists():
                    self.env['project.change.log'].sudo().create({
                        'project_id': project.id,
                        'field_name': role_field,
                        'old_value': 'None',
                        'new_value': employee.name,
                        'user_id': self.env.uid,
                        'name': f"Change Log: {role_field.replace('_', ' ').title()} - {project.name}",
                        'change_date': fields.Datetime.now(),
                    })
                    project.message_post(
                        body=f"{role_field.replace('_', ' ').title()} set to {employee.name}",
                        message_type="notification",
                        subtype_xmlid="mail.mt_comment"
                    )

        # Send notifications
        if project.pmo:
            self._send_project_creation_email(project)

        for role_field in role_status_map.keys():
            if getattr(project, role_field):
                project._send_role_assignment_email(project, role_field)

        project._check_budget_alert()

        return project

    @api.depends('sale_order_id', 'sale_order_id.state', 'sale_order_id.amount_total')
    def _compute_budget_from_so(self):
        """
        Computes project budget including taxes from confirmed Sale Orders or their lines.
        """
        for project in self:
            new_budget = 0.0

            if project.sale_order_id and project.sale_order_id.state == 'sale':
                # Direct sale order link
                new_budget = project.sale_order_id.amount_total  # includes tax
            else:
                # Check for sale orders or lines linked to this project
                related_orders = self.env['sale.order'].search([
                    ('project_id', '=', project.id),
                    ('state', '=', 'sale'),
                ])
                if related_orders:
                    new_budget = sum(related_orders.mapped('amount_total'))
                else:
                    # Fallback: check directly linked sale order lines (rare case)
                    related_order_lines = self.env['sale.order.line'].search([
                        ('project_id', '=', project.id),
                        ('order_id.state', '=', 'sale'),
                    ])
                    if related_order_lines:
                        new_budget = sum(related_order_lines.mapped('price_total'))  # includes tax

            # Update budget only if meaningfully changed
            if abs(project.budget - new_budget) > 0.005:
                project.budget = new_budget

    def _extract_ids(self, val):
        """Safely extract IDs from various formats (recordsets, lists, command tuples)."""
        if isinstance(val, models.BaseModel):
            return val.ids
        elif isinstance(val, list):
            ids = []
            for item in val:
                if isinstance(item, tuple) and len(item) == 3 and isinstance(item[2], list):
                    ids.extend(item[2])
                elif isinstance(item, models.BaseModel):
                    ids.append(item.id)
                elif isinstance(item, int):
                    ids.append(item)
            return ids
        elif isinstance(val, int):
            return [val]
        return []

    def write(self, vals):
        role_fields = {
            'project_manager': 'project_manager_status',
            'team_lead_id': 'team_lead_status',
            'department_manager_id': 'department_manager_status',
        }

        changes = []
        vals_copy = vals.copy()

        # Auto-set department_manager_id if department changes
        if 'department_id' in vals_copy:
            department = self.env['hr.department'].browse(vals_copy['department_id'])
            vals_copy['department_manager_id'] = department.manager_id.id if department.manager_id else False

        for project in self:
            local_vals = vals_copy.copy()

            # Reset statuses if roles changed
            for role_field, status_field in role_fields.items():
                if role_field in local_vals:
                    current_role = getattr(project, role_field)
                    current_id = current_role.id if isinstance(current_role, models.BaseModel) and len(current_role) == 1 else current_role.ids if hasattr(current_role, 'ids') else current_role
                    new_id = local_vals[role_field].id if isinstance(local_vals[role_field], models.BaseModel) else local_vals[role_field]
                    if current_id != new_id:
                        local_vals[status_field] = 'pending'

            # Track changes
            for field, new_val in local_vals.items():
                if field not in project._fields:
                    continue

                field_info = project._fields[field]
                old_val = getattr(project, field)

                if isinstance(field_info, fields.Many2one):
                    old_id = old_val.id if old_val and len(old_val) == 1 else False
                    new_id = new_val.id if isinstance(new_val, models.BaseModel) else new_val
                    if old_id != new_id:
                        old_label = old_val.name_get()[0][1] if old_val and old_val.exists() else ''
                        new_rec = self.env[field_info.comodel_name].browse(new_id) if new_id else None
                        new_label = new_rec.name_get()[0][1] if new_rec and new_rec.exists() else ''
                        changes.append({
                            'project_id': project.id,
                            'field_name': field,
                            'old_value': old_label,
                            'new_value': new_label,
                            'user_id': self.env.uid,
                            'name': f"Changed {field.replace('_', ' ').title()}",
                            'change_date': fields.Datetime.now(),
                        })

                elif isinstance(field_info, fields.Many2many):
                    old_ids = set(old_val.ids)
                    new_ids = set(self._extract_ids(new_val))
                    if old_ids != new_ids:
                        changes.append({
                            'project_id': project.id,
                            'field_name': field,
                            'old_value': ', '.join(old_val.mapped('name')),
                            'new_value': ', '.join(self.env[field_info.comodel_name].browse(list(new_ids)).mapped('name')),
                            'user_id': self.env.uid,
                            'name': f"Changed {field.replace('_', ' ').title()}",
                            'change_date': fields.Datetime.now(),
                        })

                else:
                    old_str = str(old_val) if old_val is not None else ''
                    new_str = str(new_val) if new_val is not None else ''
                    if old_str != new_str:
                        changes.append({
                            'project_id': project.id,
                            'field_name': field,
                            'old_value': old_str,
                            'new_value': new_str,
                            'user_id': self.env.uid,
                            'name': f"Changed {field.replace('_', ' ').title()}",
                            'change_date': fields.Datetime.now(),
                        })

        # Apply changes once
        result = super().write(vals_copy)

        # Post-write actions
        for project in self:
            if changes:
                self.env['project.change.log'].sudo().create(changes)

            if hasattr(project, '_update_status_fields'):
                project._update_status_fields()

            for role_field in role_fields.keys():
                if role_field in vals_copy and hasattr(project, '_send_role_assignment_email'):
                    project._send_role_assignment_email(project, role_field)

            if 'expense_ids' in vals_copy and hasattr(project, '_check_budget_alert'):
                project._check_budget_alert()

        return result
        for record in self:
            record.total_project = count


    # @api.model
    # def search(self, args, offset=0, limit=None, order=None, count=False):
    #     current_user = self.env.user
    #     if current_user.has_group('base.group_system'):
    #         return super().search(args, offset=offset, limit=limit, order=order, count=count)
    #     domain = ['|', '|', '|',
    #               ('pmo', '=', current_user.employee_id.id),
    #               ('project_manager', '=', current_user.employee_id.id),
    #               ('department_manager_id', '=', current_user.employee_id.id),
    #               ('team_lead_id', '=', current_user.employee_id.id)]
    #     return super().search(args + domain, offset=offset, limit=limit, order=order, count=count)

    @api.model
    def search(self, args, offset=0, limit=None, order=None, count=False):

        current_user = self.env.user

        # Superusers and Project Managers see all
        # if (current_user.has_group('base.group_system') or
        #         current_user.has_group('lba_profitability_module.group_project_manager')):
        #     return super().search(args, offset=offset, limit=limit, order=order, count=count)
        # Inside the dependent module's search method:
        if (current_user.has_group('base.group_system') or
                current_user.has_group('lba_profitability_module.group_project_manager') or
                self.env.context.get('allow_all_projects')):  # Add a context bypass
            return super().search(args, offset=offset, limit=limit, order=order, count=count)

        employee = current_user.employee_id

        if employee:
            role_domain = [
                '|', '|', '|', '|', '|',
                ('pmo', '=', employee.id),
                ('project_manager', '=', employee.id),
                ('department_manager_id', '=', employee.id),
                ('team_lead_id', '=', employee.id),
                ('message_partner_ids', 'in', [current_user.partner_id.id]),
                ('task_ids.assigned_employee_ids', '=', employee.id),
            ]

            full_domain = expression.AND([args, role_domain])

            return super().search(full_domain, offset=offset, limit=limit, order=order, count=count)

        fallback_domain = expression.AND([
            args,
            [('message_partner_ids', 'in', [current_user.partner_id.id])]
        ])

        return super().search(fallback_domain,
                              offset=offset, limit=limit, order=order, count=count)