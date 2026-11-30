frappe.ui.form.on("SaaS Subscription", {
    refresh(frm) {
        if (frm.doc.status === "Active" || frm.doc.status === "Trial") {
            frm.add_custom_button(__("Check Usage"), function() {
                frappe.call({
                    method: "saas_core.api.get_client_dashboard_data",
                    callback: function(r) {
                        if (r.message) {
                            frappe.msgprint(`Consumption: ${r.message.sent_count} / ${r.message.limit} messages.`);
                        }
                    }
                });
            });
        }
    }
});
