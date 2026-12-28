"""Trusted application handlers, registered in code and loaded lazily by workers.

Each async handler(factory, batch_id, item_id, payload) owns its transactions.
Handlers must recheck item versions/status under the batch lock and be safe to
replay after a worker loss. Broker messages never select arbitrary functions.
"""

from app.services.invoice_analysis import analyze_handler, refresh_handler
from app.services.invoice_confirmations import generate_failed, generate_handler

HANDLERS: dict = {"analyze": analyze_handler, "refresh": refresh_handler, "generate": generate_handler}
FAILURE_HANDLERS: dict = {"generate": generate_failed}
