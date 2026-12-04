# Odoo API Connector Gateway (Odoo 12 to Latest)

Connect any Odoo version (**12, 13, 14, 15, 16, 17, 18+**) to the GE LOGIQ Totus Web DICOM Viewer in **strictly Read-Only + Zoom-Only** mode.

## 1. Generate an Odoo API Key
1. Log in as `admin` at `http://localhost:8080`.
2. Open **Admin Panel → Odoo API Connector Gateway**.
3. Enter a label (e.g., `Odoo Production`) and click **Generate Odoo API Key**.
4. Copy the generated key (`odoo_...`).

## 2. Use in Any Odoo Version (12 – 18+)

Copy `ge_logiq_gateway_client.py` into your Odoo module and call it from any button on your Patient / Radiology / OPD model:

```python
from .ge_logiq_gateway_client import GeLogiqOdooGateway

def action_view_ultrasound(self):
    self.ensure_one()
    gw = GeLogiqOdooGateway(
        base_url="http://192.168.1.121:8080",
        api_key="odoo_PASTE_YOUR_KEY_HERE",
    )
    return gw.odoo_act_url_action(patient_id=self.patient_id or "")
```

Or embed directly in an Odoo QWeb template / HTML field using an `<iframe>`:

```xml
<iframe src="http://192.168.1.121:8080/api/odoo/viewer?api_key=odoo_YOUR_KEY&amp;patient_id=P001"
        style="width:100%; height:650px; border:none;"></iframe>
```

## 3. Security Guarantees
- **View & Zoom Only**: The embedded viewer only exposes Zoom In, Zoom Out, Reset Zoom, Drag-to-Pan, Filmstrip switching, and Cine Play/Pause.
- **No Edit / No Delete**: Odoo API keys only grant access to `/api/odoo/*` (`GET` endpoints) and cannot modify patient info, annotations, config, or delete studies.
