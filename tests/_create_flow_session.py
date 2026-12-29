"""Create a session in the worker using the real daemon and its keyless echo model."""

import os
import sys
from unittest.mock import patch

import frappe
from frappe.flow.lib.session import new_session

frappe.init(site=sys.argv[1], sites_path=os.path.abspath("sites"))
frappe.connect()

# Frappe requires a registered model to provision the Assistant. Only replace
# the model sent to the daemon, leaving the real socket and callback settings.
model = "Docker test"
if not frappe.db.exists("Flow Model", model):
    frappe.get_doc(
        doctype="Flow Model", title=model, model_id="openai/gpt-4o-mini", enabled=1
    ).insert()

with patch("frappe.flow.lib.model.model_config", return_value={"model": "mock"}):
    session = new_session(model=model)
print(session.name)
