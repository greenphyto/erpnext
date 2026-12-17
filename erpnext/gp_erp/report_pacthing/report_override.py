import frappe.core.doctype.report.report as report_module

from erpnext.gp_erp.report_controllers.registry import REPORT_OVERRIDES

_original = report_module.get_report_module_dotted_path


def _patched(module, report_name):
	return REPORT_OVERRIDES.get(report_name) or _original(module, report_name)


def apply():
	report_module.get_report_module_dotted_path = _patched
	assert report_module.get_report_module_dotted_path is _patched
