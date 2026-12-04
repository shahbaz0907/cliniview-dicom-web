"""
Universal Odoo (v12 - v18+) Connector Client for GE LOGIQ Totus Web DICOM Gateway.
Read-Only & Zoom-Only: Odoo users can only view & zoom images; no edit/delete is permitted.
"""

import json
import urllib.parse
import urllib.request


class GeLogiqOdooGateway:
    def __init__(self, base_url, api_key):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def _get(self, path, params=None):
        query = urllib.parse.urlencode(params or {})
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        req = urllib.request.Request(url, headers={"X-Odoo-API-Key": self.api_key})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def ping(self):
        return self._get("/api/odoo/ping")

    def get_studies(self, patient_id="", patient_name="", accession_number=""):
        params = {}
        if patient_id:
            params["patient_id"] = patient_id
        if patient_name:
            params["patient_name"] = patient_name
        if accession_number:
            params["accession_number"] = accession_number
        return self._get("/api/odoo/studies", params=params)

    def get_viewer_url(self, study_uid="", patient_id="", accession_number=""):
        params = {"api_key": self.api_key}
        if study_uid:
            params["study_uid"] = study_uid
        if patient_id:
            params["patient_id"] = patient_id
        if accession_number:
            params["accession_number"] = accession_number
        return f"{self.base_url}/api/odoo/viewer?{urllib.parse.urlencode(params)}"

    def odoo_act_url_action(self, study_uid="", patient_id="", accession_number="", target="new"):
        """Return an ir.actions.act_url dict compatible with Odoo 12, 13, 14, 15, 16, 17, 18+."""
        return {
            "type": "ir.actions.act_url",
            "url": self.get_viewer_url(
                study_uid=study_uid,
                patient_id=patient_id,
                accession_number=accession_number,
            ),
            "target": target,
        }
