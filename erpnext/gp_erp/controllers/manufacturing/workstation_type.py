from frappe.utils import flt

from erpnext.manufacturing.doctype.workstation_type.workstation_type import WorkstationType


class WorkstationTypeGP(WorkstationType):
    def before_save(self):
        self.set_hour_rate()

    def set_hour_rate(self):
        self.hour_rate = (
            flt(self.hour_rate_labour)
            + flt(self.hour_rate_electricity)
            + flt(self.hour_rate_consumable)
            + flt(self.hour_rate_rent)
        )
